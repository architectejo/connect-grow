"""Accueil public agrégé (PERF-1b). Orchestration seulement : aucun modèle, aucune donnée personnalisée.

Chaque bloc vient d'une fonction publique `public_home_*` du `services.py` de son domaine (listes de dictionnaires JSON).
La réponse est identique pour tous les visiteurs ; elle est mise en cache par bloc dans le cache partagé.
"""
import json
import logging
import random
import re
import uuid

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


# --- Cache par bloc : origine canonique et jeton de génération ---------------------------------------------------
#
# Clé d'un bloc : `home:v1:<génération>:<origine>:<bloc>` (les URL de médias sont absolues, donc le contenu dépend de
# l'origine). Chaque bloc a un jeton de génération `home:v1:gen:<bloc>`, sans expiration (six clés au plus).
# Invalider un bloc = remplacer son jeton : les entrées de l'ancienne génération, pour toutes les origines, ne sont
# plus jamais lues et expirent seules. Un jeton perdu (purge du cache) est recréé avec une valeur neuve : un bloc
# invalidé n'est jamais resservi.
GENERATION_PREFIX = f'{CACHE_PREFIX}gen:'
ORIGIN_HOST_MAX_LENGTH = 100
MAX_PORT = 65535
# Hôte canonique : minuscules, labels non vides, sans point final (ou IPv6 entre crochets) ; port sans zéro initial.
_CANONICAL_HOST_RE = re.compile(
    r'(?:[a-z0-9-]+(?:\.[a-z0-9-]+)*|\[[0-9a-f:.]+\])(?::(?P<port>[1-9][0-9]{0,4}))?')


def cacheable_origin(request):
    """`schéma:hôte[:port]` utilisable dans une clé de cache, ou None si l'en-tête Host n'est pas canonique.

    `get_host()` renvoie l'en-tête brut : `A.EXAMPLE`, `a.example.` ou `a.example:0001` passent `ALLOWED_HOSTS`.
    Ces variantes sont calculées sans cache (ni lecture ni écriture) : seule la forme canonique d'un hôte autorisé
    peut créer des clés.
    """
    host = request.get_host()
    if len(host) > ORIGIN_HOST_MAX_LENGTH:
        return None
    match = _CANONICAL_HOST_RE.fullmatch(host)
    if match is None or (match['port'] and int(match['port']) > MAX_PORT):
        return None
    return f'{request.scheme}:{host}'


def generation_key(block):
    return f'{GENERATION_PREFIX}{block}'


def cache_key(block, origin, generation):
    return f'{CACHE_PREFIX}{generation}:{origin}:{block}'


def _jsonable(rows):
    """Types simples uniquement : ce qui est mis en cache est ce qui est renvoyé (aucun écart entre chaud et froid)."""
    return json.loads(json.dumps(list(rows), cls=JSONEncoder))


def _read_generations(shared, blocks):
    """Jeton courant de chaque bloc. Un jeton absent est créé par `add` (un seul processus gagne), puis relu."""
    keys = {block: generation_key(block) for block in blocks}
    found = shared.get_many(list(keys.values()))
    missing = [key for key in keys.values() if key not in found]
    if missing:
        for key in missing:
            shared.add(key, uuid.uuid4().hex, timeout=None)
        found.update(shared.get_many(missing))
    return {block: found[key] for block, key in keys.items() if key in found}


def _read_cache(request, blocks):
    """Renvoie `(clés, entrées)`. `clés` : clé de chaque bloc sous le jeton lu AVANT le calcul (un bloc recalculé
    pendant une invalidation est écrit sous l'ancien jeton, donc jamais servi). Vide si l'origine n'est pas
    canonique ou si les jetons sont illisibles : calcul direct, sans mise en cache."""
    origin = cacheable_origin(request)
    if origin is None:
        return {}, {}
    try:
        shared = caches[CACHE_ALIAS]
        generations = _read_generations(shared, blocks)
    except Exception:  # noqa: BLE001 - la panne du cache ne doit pas casser l'accueil
        logger.warning("Jetons de génération de l'accueil illisibles : calcul direct, sans mise en cache.",
                       exc_info=True)
        return {}, {}
    keys = {block: cache_key(block, origin, generation) for block, generation in generations.items()}
    if not keys:
        return {}, {}
    try:
        found = shared.get_many(list(keys.values()))
    except Exception:  # noqa: BLE001
        logger.warning("Blocs de l'accueil illisibles dans le cache : calcul direct.", exc_info=True)
        return keys, {}
    return keys, {block: found[key] for block, key in keys.items() if key in found}


def _write_cache(keys, fresh):
    data = {keys[block]: entry for block, entry in fresh.items() if block in keys}
    if not data:
        return
    try:
        failed = caches[CACHE_ALIAS].set_many(data, timeout=HOME_CACHE_TTL + random.randint(0, HOME_CACHE_JITTER))
    except Exception:  # noqa: BLE001
        logger.warning("Blocs de l'accueil non écrits dans le cache (%s) : ils seront recalculés.",
                       ', '.join(b for b in fresh if b in keys), exc_info=True)
        return
    if failed:
        logger.warning("Blocs de l'accueil partiellement écrits dans le cache : %d clé(s) refusée(s).", len(failed))


def invalidate(blocks=BLOCKS):
    """Rend périmés des blocs pour toutes les origines en remplaçant leur jeton de génération (retrait de contenu
    public). Renvoie False si l'invalidation n'a pas pu être vérifiée : l'expiration naturelle prend alors le relais."""
    keys = [generation_key(block) for block in blocks]
    try:
        shared = caches[CACHE_ALIAS]
        before = shared.get_many(keys)
        shared.set_many({key: uuid.uuid4().hex for key in keys}, timeout=None)
        after = shared.get_many(keys)
    except Exception:  # noqa: BLE001
        logger.warning("Cache de l'accueil non invalidé (%s) : cache partagé indisponible.", ', '.join(blocks),
                       exc_info=True)
        return False
    # `DatabaseCache.set` ignore silencieusement une erreur d'écriture (base verrouillée) : on vérifie le résultat.
    unchanged = [key for key in keys if key in before and after.get(key) == before[key]]
    if unchanged:
        logger.warning("Cache de l'accueil non invalidé : jeton(s) inchangé(s) %s.", ', '.join(unchanged))
        return False
    return True


def build_home(request, blocks=BLOCKS):
    """Renvoie `{generated_at, blocks}` ; `blocks` : blocs demandés (ordre canonique appliqué)."""
    wanted = [b for b in BLOCKS if b in set(blocks)]
    keys, entries = _read_cache(request, wanted)
    with public_read_memo():  # lectures publiques partagées entre blocs (mêmes organisations, mêmes villes)
        fresh, result = _compute(request, wanted, entries)
    _write_cache(keys, fresh)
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
