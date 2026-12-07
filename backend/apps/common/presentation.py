"""Petits assemblages de présentation partagés par les domaines `jobs` et `tenders` (lecture par `services.py`)."""
from rest_framework import serializers

from apps.catalog import services as catalog_services
from apps.common.contexts import CONTEXT_ORGANIZATION
from apps.identity import services as identity_services


def iso(value):
    return serializers.DateTimeField().to_representation(value) if value else None


def public_organization_ids(organization_ids) -> set:
    """Parmi `organization_ids`, les organisations publiques (par lot)."""
    keys = [(CONTEXT_ORGANIZATION, pk) for pk in set(organization_ids)]
    if not keys:
        return set()
    flags = identity_services.get_seller_context_public_flags(keys)
    return {pk for (kind, pk) in keys if flags.get((kind, pk))}


def organization_cards(request, organization_ids) -> dict:
    """`{id: {id, name, logo}}`, par lot."""
    ids = set(organization_ids)
    summaries = identity_services.get_seller_summaries([(CONTEXT_ORGANIZATION, pk) for pk in ids])
    cards = {}
    for pk in ids:
        summary = summaries.get((CONTEXT_ORGANIZATION, pk))
        photo = summary.photo if summary else None
        cards[pk] = {
            'id': str(pk), 'name': summary.display_name if summary else "Organisation indisponible",
            'logo': request.build_absolute_uri(photo) if photo else None,
        }
    return cards


def _named(info_by_id, pk):
    info = info_by_id.get(pk)
    return {'id': str(info.id), 'name': info.name} if info else None


def city_cards(city_ids) -> dict:
    wanted = {pk for pk in city_ids if pk}
    found = catalog_services.get_cities_by_ids(wanted)
    return {pk: _named(found, pk) for pk in wanted}


def category_cards(category_ids) -> dict:
    wanted = {pk for pk in category_ids if pk}
    found = catalog_services.get_categories_by_ids(wanted)
    return {pk: _named(found, pk) for pk in wanted}
