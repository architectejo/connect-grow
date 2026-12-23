"""Interface publique du domaine `catalog`.

Les autres domaines ne lisent jamais les modèles de `catalog` : ils passent par
ces fonctions, qui renvoient des structures immuables et offrent des variantes
par lot (`*_by_ids`) pour éviter les requêtes N+1 là où une jointure ORM
existait avant le découplage (ADR 0002).
"""
import uuid
from dataclasses import dataclass
from typing import Iterable, Optional

from django.db.models import Q

from apps.common.utils import get_public_read_memo, parse_uuid

from .models import Category, City, Commune, ForbiddenItem, normalize_key


@dataclass(frozen=True)
class CityInfo:
    id: uuid.UUID
    name: str
    slug: str


@dataclass(frozen=True)
class CommuneInfo:
    id: uuid.UUID
    name: str
    city_id: uuid.UUID
    city_name: str


@dataclass(frozen=True)
class CategoryInfo:
    id: uuid.UUID
    name: str
    slug: str
    icon: str


def _valid_ids(ids: Iterable) -> set:
    return {parsed for parsed in (parse_uuid(i) for i in ids) if parsed is not None}


def _city_info(city: City) -> CityInfo:
    return CityInfo(id=city.id, name=city.name, slug=city.slug)


def _commune_info(commune: Commune) -> CommuneInfo:
    return CommuneInfo(id=commune.id, name=commune.name, city_id=commune.city_id, city_name=commune.city.name)


def _category_info(category: Category) -> CategoryInfo:
    return CategoryInfo(id=category.id, name=category.name, slug=category.slug, icon=category.icon)


# --- Villes ---------------------------------------------------------------

def get_cities_by_ids(ids: Iterable) -> dict:
    """Villes indexées par UUID, en une requête."""
    wanted = _valid_ids(ids)
    if not wanted:
        return {}
    memo = get_public_read_memo()  # accueil agrégé : une ville lue n'est pas relue (PERF-1b)
    if memo is None:
        return {c.id: _city_info(c) for c in City.objects.filter(id__in=wanted)}
    store = memo.setdefault('cities', {})
    missing = [pk for pk in wanted if pk not in store]
    if missing:
        found = {c.id: _city_info(c) for c in City.objects.filter(id__in=missing)}
        store.update({pk: found.get(pk) for pk in missing})
    return {pk: store[pk] for pk in wanted if store[pk] is not None}


def city_exists(city_id) -> bool:
    parsed = parse_uuid(city_id)
    return parsed is not None and City.objects.filter(id=parsed).exists()


def get_city_id_by_slug(slug: str) -> Optional[uuid.UUID]:
    return City.objects.filter(slug=slug).values_list('id', flat=True).first()


# --- Communes -------------------------------------------------------------

def get_communes_by_ids(ids: Iterable) -> dict:
    """Communes (avec nom de la ville) indexées par UUID, en une requête."""
    wanted = _valid_ids(ids)
    if not wanted:
        return {}
    memo = get_public_read_memo()  # accueil agrégé : une commune lue n'est pas relue (PERF-1b)
    if memo is None:
        return {c.id: _commune_info(c) for c in Commune.objects.select_related('city').filter(id__in=wanted)}
    store = memo.setdefault('communes', {})
    missing = [pk for pk in wanted if pk not in store]
    if missing:
        found = {c.id: _commune_info(c) for c in Commune.objects.select_related('city').filter(id__in=missing)}
        store.update({pk: found.get(pk) for pk in missing})
    return {pk: store[pk] for pk in wanted if store[pk] is not None}


def commune_exists(commune_id) -> bool:
    parsed = parse_uuid(commune_id)
    return parsed is not None and Commune.objects.filter(id=parsed).exists()


def commune_belongs_to_city(commune_id, city_id) -> bool:
    """Vrai si la commune existe et appartient à cette ville."""
    commune, city = parse_uuid(commune_id), parse_uuid(city_id)
    return commune is not None and city is not None and Commune.objects.filter(id=commune, city_id=city).exists()


# Plafond de la liste d'identifiants renvoyée pour une clause `IN (...)` côté appelant :
# SQLite limite le nombre de variables d'une requête, et une ville compte quelques dizaines
# de communes. Au-delà, il faudra un autre mécanisme (table de zones, pagination).
MAX_COMMUNE_IDS = 500


def get_commune_ids_for_city(city_id) -> list:
    """UUID des communes d'une ville (remplace le filtre `commune__city`), plafonné à MAX_COMMUNE_IDS."""
    parsed = parse_uuid(city_id)
    if parsed is None:
        return []
    return list(Commune.objects.filter(city_id=parsed).order_by('id').values_list('id', flat=True)[:MAX_COMMUNE_IDS])


def search_commune_ids(text: str) -> list:
    """UUID des communes dont le nom, ou celui de la ville, contient `text`
    (remplace les filtres `commune__name__icontains` et `commune__city__name__icontains`),
    plafonné à MAX_COMMUNE_IDS. Note : `icontains` ne neutralise la casse qu'en ASCII sous SQLite."""
    return list(
        Commune.objects.filter(Q(name__icontains=text) | Q(city__name__icontains=text))
        .order_by('id').values_list('id', flat=True)[:MAX_COMMUNE_IDS]
    )


# --- Catégories -----------------------------------------------------------

def get_categories_by_ids(ids: Iterable) -> dict:
    """Catégories indexées par UUID, en une requête."""
    wanted = _valid_ids(ids)
    if not wanted:
        return {}
    return {c.id: _category_info(c) for c in Category.objects.filter(id__in=wanted)}


def category_exists(category_id) -> bool:
    parsed = parse_uuid(category_id)
    return parsed is not None and Category.objects.filter(id=parsed).exists()


def existing_category_ids(ids: Iterable) -> set:
    """Sous-ensemble des UUID qui désignent bien une catégorie."""
    wanted = _valid_ids(ids)
    if not wanted:
        return set()
    return set(Category.objects.filter(id__in=wanted).values_list('id', flat=True))


def get_category_id_by_slug(slug: str) -> Optional[uuid.UUID]:
    return Category.objects.filter(slug=slug).values_list('id', flat=True).first()


# --- Produits interdits ---------------------------------------------------

def get_forbidden_keywords() -> list:
    """Mots-clés interdits sous forme normalisée (casefold, espaces réduits) : la casse
    est traitée en Python, pas par la base (SQLite et MySQL se comportent différemment)."""
    return list(ForbiddenItem.objects.values_list('keyword_key', flat=True))


def find_forbidden_keywords(text: str) -> list:
    """Mots-clés interdits présents dans `text`, sans tenir compte de la casse."""
    haystack = normalize_key(text)
    return [k for k in get_forbidden_keywords() if k in haystack]


# --- Accueil public agrégé (PERF-1b) -------------------------------------------------------------------------

def public_home_categories(request=None) -> list:
    """Catégories telles que `GET marketplace/categories/` les renvoie (liste de dictionnaires JSON)."""
    from .serializers import CategorySerializer

    return CategorySerializer(Category.objects.all(), many=True, context={'request': request}).data


def public_home_cities(request=None) -> list:
    """Villes avec leurs communes imbriquées, telles que `GET marketplace/cities/` les renvoie."""
    from .serializers import CitySerializer

    return CitySerializer(City.objects.all().prefetch_related('communes'), many=True, context={'request': request}).data
