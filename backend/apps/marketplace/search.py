"""Recherche et tri des offres publiques (L1-06, CDC 3.3 et 3.5) : filtres, tris, validation des paramètres.

Règle 4 : la note d'offre n'intervient QUE sur demande explicite (`min_rating`, `sort=rating`), jamais dans l'ordre
par défaut. Les référentiels (catalogue) et l'identité sont lus par leurs services, sans jointure. Une valeur
invalide répond 400 `{detail, code, field}` plutôt que d'être ignorée.
"""
from decimal import Decimal, InvalidOperation

from django.db.models import Case, IntegerField, Q, Value, When
from rest_framework import status

from apps.catalog import services as catalog_services
from apps.common.contexts import CONTEXT_ORGANIZATION, CONTEXT_PROVIDER, CONTEXT_USER
from apps.common.exception_handler import CodedAPIException
from apps.common.utils import parse_uuid
from apps.identity import services as identity_services
from apps.reviews import services as reviews_services

from . import services
from .models import Offer

PRICE_LIMIT = Decimal('99999999.99')  # borne de Offer.price (10 chiffres dont 2 décimales)
SELLER_TYPES = (CONTEXT_USER, CONTEXT_PROVIDER, CONTEXT_ORGANIZATION)
SORT_RELEVANCE, SORT_RECENT, SORT_PRICE_ASC, SORT_PRICE_DESC, SORT_RATING, SORT_DISTANCE = (
    'relevance', 'recent', 'price_asc', 'price_desc', 'rating', 'distance',
)
SORTS = (SORT_RELEVANCE, SORT_RECENT, SORT_PRICE_ASC, SORT_PRICE_DESC, SORT_RATING, SORT_DISTANCE)
ID_CHUNK = 500  # lots d'identifiants : reste sous la limite de variables de SQLite


def invalid(field, code, message):
    return CodedAPIException(message, code, status.HTTP_400_BAD_REQUEST, extra={'field': field})


def parse_price(value):
    """Prix de filtre, borné à la plage du champ ; None si ce n'est pas un nombre fini."""
    try:
        price = Decimal(value.strip())
    except (InvalidOperation, AttributeError):
        return None
    if not price.is_finite():
        return None
    return max(-PRICE_LIMIT, min(PRICE_LIMIT, price)).quantize(Decimal('0.01'))


def _parse_bool(params, name):
    raw = params.get(name)
    if raw is None or raw == '':
        return None
    value = raw.strip().lower()
    if value not in ('true', 'false'):
        raise invalid(name, 'invalid_filter', "Valeur attendue : true ou false.")
    return value == 'true'


def _id_or_slug(value, by_slug):
    parsed = parse_uuid(value)
    return parsed if parsed is not None else by_slug(value.strip())


def read_sort(params):
    """Tri explicite demandé (`sort`) ; None si absent. Valeur inconnue : 400."""
    sort = params.get('sort')
    if sort is None or sort == '':
        return None
    if sort not in SORTS:
        raise invalid('sort', 'invalid_sort', f"Tri inconnu. Valeurs possibles : {', '.join(SORTS)}.")
    return sort


def filter_offers(queryset, params):
    """Applique les filtres de la recherche (combinables, ET logique) à un queryset d'offres publiques."""
    search = params.get('search')
    if search and search.strip():
        queryset = queryset.filter(Q(title__icontains=search.strip()) | Q(description__icontains=search.strip()))

    category = params.get('category')
    if category:
        category_id = _id_or_slug(category, catalog_services.get_category_id_by_slug)
        queryset = queryset.filter(category_id=category_id) if category_id else queryset.none()

    # Les filtres ville/lieu deviennent `commune_id IN (...)`, plafonnés par catalog.services.
    location = params.get('location')
    if location:
        queryset = queryset.filter(commune_id__in=catalog_services.search_commune_ids(location))

    city = params.get('city')
    if city:
        city_id = _id_or_slug(city, catalog_services.get_city_id_by_slug)
        queryset = queryset.filter(
            commune_id__in=catalog_services.get_commune_ids_for_city(city_id) if city_id else [],
        )

    commune = params.get('commune')
    if commune:
        commune_id = parse_uuid(commune)
        if commune_id is None:
            raise invalid('commune', 'invalid_commune', "Identifiant de commune invalide.")
        queryset = queryset.filter(commune_id=commune_id)

    currency = params.get('currency')
    if currency:
        if currency not in dict(Offer.CURRENCY_CHOICES):
            raise invalid('currency', 'invalid_currency', "Devise inconnue : USD ou CDF.")
        queryset = queryset.filter(currency=currency)

    condition = params.get('condition')
    if condition:
        if condition not in dict(Offer.CONDITION_CHOICES):
            raise invalid('condition', 'invalid_condition', "État inconnu.")
        queryset = queryset.filter(condition=condition)

    post_type = params.get('post_type')
    if post_type:
        if post_type not in dict(Offer.OFFER_TYPE_CHOICES):
            raise invalid('post_type', 'invalid_post_type', "Type d'offre inconnu : PRODUIT ou SERVICE.")
        queryset = queryset.filter(offer_type=post_type)

    is_exchangeable = params.get('is_exchangeable')
    # Troc désactivé : le filtre est ignoré (comme tout paramètre inconnu).
    if is_exchangeable is not None and services.is_exchange_enabled():
        queryset = queryset.filter(is_exchangeable=is_exchangeable.lower() == 'true')

    queryset = _filter_price(queryset, params)

    quote_only = _parse_bool(params, 'quote_only')
    if quote_only is not None:
        queryset = queryset.filter(is_quote_only=quote_only)

    queryset = _filter_seller(queryset, params)

    min_rating = params.get('min_rating')
    if min_rating:
        try:
            minimum = Decimal(min_rating.strip())
        except (InvalidOperation, AttributeError):
            minimum = None
        if minimum is None or not minimum.is_finite() or not Decimal(1) <= minimum <= Decimal(5):
            raise invalid('min_rating', 'invalid_rating', "La note minimale doit être un nombre entre 1 et 5.")
        queryset = queryset.filter(id__in=reviews_services.get_offer_ids_rated_at_least(minimum))
    return queryset


def _filter_price(queryset, params):
    bounds = {}
    for name in ('price_min', 'price_max'):
        raw = params.get(name)
        if not raw:
            continue
        price = parse_price(raw)
        if price is None or price < 0:
            raise invalid(name, 'invalid_price', "Le prix doit être un nombre positif ou nul.")
        bounds[name] = price
    if len(bounds) == 2 and bounds['price_min'] > bounds['price_max']:
        raise invalid('price_min', 'invalid_price_range', "Le prix minimum dépasse le prix maximum.")
    if bounds:
        # Une offre sur devis n'a pas de prix : elle n'entre dans aucune fourchette.
        queryset = queryset.filter(is_quote_only=False)
    if 'price_min' in bounds:
        queryset = queryset.filter(price__gte=bounds['price_min'])
    if 'price_max' in bounds:
        queryset = queryset.filter(price__lte=bounds['price_max'])
    return queryset


def _filter_seller(queryset, params):
    seller_type = params.get('seller_type')
    if seller_type and seller_type not in SELLER_TYPES:
        raise invalid('seller_type', 'invalid_seller_type', "Type de vendeur inconnu : USER, PROVIDER ou ORGANIZATION.")
    seller = params.get('seller')
    if seller:
        seller_id = parse_uuid(seller)
        if seller_id is None:
            raise invalid('seller', 'invalid_seller', "Identifiant de vendeur invalide.")
        queryset = queryset.filter(seller_context_id=seller_id)
    if seller_type:
        queryset = queryset.filter(seller_context_type=seller_type)

    org_type = params.get('org_type')
    if org_type:
        # Une valeur inconnue lève un 400 (`invalid_org_type`) côté identity. Sous-requête : pas de liste d'ids.
        organizations = identity_services.public_organizations_queryset({'org_type': org_type})
        queryset = queryset.filter(
            seller_context_type=CONTEXT_ORGANIZATION, seller_context_id__in=organizations.values('id'),
        )
    return queryset


def order_by_price(queryset, descending=False):
    """Tri par prix : les offres sur devis (sans prix) sont toujours en dernier."""
    quote_last = Case(When(is_quote_only=True, then=Value(1)), default=Value(0), output_field=IntegerField())
    return queryset.order_by(quote_last, '-price' if descending else 'price', '-created_at', 'id')


def apply_sort(queryset, sort, near_commune_id=None):
    """Tri explicite hors note (`rating` est traité par `order_ids_by_rating`, il ne se fait pas en SQL)."""
    if sort == SORT_RECENT:
        return queryset.order_by('-created_at', 'id')
    if sort == SORT_PRICE_ASC:
        return order_by_price(queryset)
    if sort == SORT_PRICE_DESC:
        return order_by_price(queryset, descending=True)
    return services.order_by_relevance(queryset, near_commune_id)


def order_ids_by_rating(queryset):
    """Identifiants du queryset triés par note d'offre affichée décroissante (tri EXPLICITE). `queryset` doit
    déjà être classé par pertinence : il sert de départage final. Sans note affichée (sous le seuil d'avis) : en
    dernier. Notes lues par lots dans `reviews` (une requête par lot)."""
    ids = list(queryset.values_list('id', flat=True))
    ratings = {}
    for start in range(0, len(ids), ID_CHUNK):
        ratings.update(reviews_services.get_offer_ratings(ids[start:start + ID_CHUNK]))

    def key(offer_id):
        summary = ratings.get(offer_id)
        if summary is None or summary.average is None:
            return (1, 0.0, 0)
        return (0, -summary.average, -summary.count)

    return sorted(ids, key=key)  # tri stable : l'ordre de pertinence départage


def load_in_order(queryset, ids):
    """Offres de `ids` dans cet ordre (page d'un tri calculé hors SQL)."""
    found = {}
    for start in range(0, len(ids), ID_CHUNK):
        found.update({o.id: o for o in queryset.filter(id__in=ids[start:start + ID_CHUNK])})
    return [found[i] for i in ids if i in found]
