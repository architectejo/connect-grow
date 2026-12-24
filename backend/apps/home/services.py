"""Accueil public agrégé (PERF-1b). Orchestration seulement : aucun modèle, aucune donnée personnalisée.

Chaque bloc vient d'une fonction publique `public_home_*` du `services.py` de son domaine (listes de dictionnaires JSON).
La réponse est identique pour tous les visiteurs ; elle est mise en cache par bloc dans le cache partagé.
"""
import json
import logging
import random

from django.core.cache import caches
from django.utils import timezone
from rest_framework.utils.encoders import JSONEncoder

from apps.campaigns import services as campaigns_services
from apps.catalog import services as catalog_services
from apps.events import services as events_services
from apps.common.utils import public_read_memo
from apps.jobs import services as jobs_services
from apps.marketplace import services as marketplace_services

logger = logging.getLogger(__name__)

# Paramètres d'affichage (non surchargeables par le client), pas des règles de marché.
HOME_LIMITS = {'posts': 8, 'events': 3, 'campaigns': 3, 'jobs': 3}
HOME_CACHE_TTL = 60
HOME_CACHE_JITTER = 10
CACHE_ALIAS = 'shared'
CACHE_PREFIX = 'home:v1:'

# Ordre canonique de la réponse.
BLOCKS = ('categories', 'cities', 'posts', 'events', 'campaigns', 'jobs')

BLOCK_UNAVAILABLE = 'block_unavailable'


def _load_categories(request):
    return catalog_services.public_home_categories(request)


def _load_cities(request):
    return catalog_services.public_home_cities(request)


def _load_posts(request):
    return marketplace_services.public_home_posts(request, HOME_LIMITS['posts'])


def _load_events(request):
    return events_services.public_home_events(request, HOME_LIMITS['events'])


def _load_campaigns(request):
    return campaigns_services.public_home_campaigns(request, HOME_LIMITS['campaigns'])


def _load_jobs(request):
    return jobs_services.public_home_offers(request, HOME_LIMITS['jobs'])


LOADERS = {
    'categories': _load_categories, 'cities': _load_cities, 'posts': _load_posts,
    'events': _load_events, 'campaigns': _load_campaigns, 'jobs': _load_jobs,
}


HOSTS_KEY = f'{CACHE_PREFIX}origins'


def origin_of(request):
    """`schéma:hôte` de la requête : les URL de médias sont absolues, donc le cache dépend de l'origine
    (borné par `ALLOWED_HOSTS`, déjà contrôlé avant la vue)."""
    return f'{request.scheme}:{request.get_host()}'


def cache_key(block, origin):
    return f'{CACHE_PREFIX}{origin}:{block}'


def _jsonable(rows):
    """Types simples uniquement : ce qui est mis en cache est ce qui est renvoyé (aucun écart entre chaud et froid)."""
    return json.loads(json.dumps(list(rows), cls=JSONEncoder))


def _read_cache(blocks, origin):
    try:
        found = caches[CACHE_ALIAS].get_many([cache_key(b, origin) for b in blocks])
    except Exception:  # noqa: BLE001 - la panne du cache ne doit pas casser l'accueil
        logger.warning("Cache de l'accueil illisible : calcul direct.", exc_info=True)
        return {}
    return {b: found[cache_key(b, origin)] for b in blocks if cache_key(b, origin) in found}


def _write_cache(entries, origin):
    if not entries:
        return
    try:
        shared = caches[CACHE_ALIAS]
        shared.set_many({
            cache_key(b, origin): entry for b, entry in entries.items()
        }, timeout=HOME_CACHE_TTL + random.randint(0, HOME_CACHE_JITTER))
        known = shared.get(HOSTS_KEY) or []
        if origin not in known:  # registre des origines servies, pour l'invalidation (sans durée d'expiration)
            shared.set(HOSTS_KEY, [*known, origin], timeout=None)
    except Exception:  # noqa: BLE001
        logger.warning("Cache de l'accueil non écrit.", exc_info=True)


def invalidate(blocks=BLOCKS):
    """Retire des blocs du cache (retrait de contenu public). Sans effet si le cache est indisponible."""
    try:
        shared = caches[CACHE_ALIAS]
        shared.delete_many([cache_key(b, origin) for origin in shared.get(HOSTS_KEY) or [] for b in blocks])
    except Exception:  # noqa: BLE001
        logger.warning("Cache de l'accueil non invalidé.", exc_info=True)


def build_home(request, blocks=BLOCKS):
    """Renvoie `{generated_at, blocks}` ; `blocks` : blocs demandés (ordre canonique appliqué)."""
    wanted = [b for b in BLOCKS if b in set(blocks)]
    origin = origin_of(request)
    entries = _read_cache(wanted, origin)
    with public_read_memo():  # lectures publiques partagées entre blocs (mêmes organisations, mêmes villes)
        fresh, result = _compute(request, wanted, entries)
    _write_cache(fresh, origin)
    dates = [e['generated_at'] for e in result.values() if e['generated_at']]
    generated_at = (min(dates) if dates else timezone.now().isoformat())
    return {
        'generated_at': generated_at,
        'blocks': {b: {k: v for k, v in e.items() if k != 'generated_at'} for b, e in result.items()},
    }


def _compute(request, wanted, entries):
    fresh = {}
    result = {}
    for block in wanted:
        if block in entries:
            result[block] = entries[block]
            continue
        try:
            rows = _jsonable(LOADERS[block](request))
        except Exception:  # noqa: BLE001 - un bloc en erreur n'affecte pas les autres
            logger.exception("Bloc d'accueil « %s » en erreur.", block)
            result[block] = {'status': 'error', 'count': 0, 'results': [], 'code': BLOCK_UNAVAILABLE,
                             'generated_at': None}
            continue
        entry = {'status': 'ok', 'count': len(rows), 'results': rows, 'generated_at': timezone.now().isoformat()}
        result[block] = fresh[block] = entry
    return fresh, result


def all_failed(payload):
    blocks = payload['blocks']
    return bool(blocks) and all(b['status'] == 'error' for b in blocks.values())


def any_failed(payload):
    return any(b['status'] == 'error' for b in payload['blocks'].values())
