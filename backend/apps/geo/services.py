"""Logique de localisation (L1-10). Les coordonnées du visiteur ne sont ni stockées ni journalisées."""
import hashlib
import hmac
import math
from dataclasses import dataclass

from django.conf import settings as django_settings
from django.db import transaction
from django.db.models import ExpressionWrapper, F, FloatField, Value
from django.utils import timezone
from rest_framework import status

from apps.common.exception_handler import CodedAPIException
from apps.moderation.services import record_audit

from .models import TARGET_OFFER, TARGET_ORGANIZATION, GeoConsent, GeoPoint, GeoSettings, ProvenanceVisit

EARTH_RADIUS_KM = 6371.0088
KM_PER_DEGREE = 111.32
TARGET_TYPES = (TARGET_OFFER, TARGET_ORGANIZATION)
ACTION_CONSENT_GRANTED = 'geo.consent_granted'
ACTION_CONSENT_REVOKED = 'geo.consent_revoked'
ACTION_POINT_SET = 'geo.point_set'
ACTION_POINT_CLEARED = 'geo.point_cleared'


def _error(message, code, http=status.HTTP_400_BAD_REQUEST, field=None):
    return CodedAPIException(message, code, http, extra={'field': field} if field else None)


def get_settings() -> GeoSettings:
    return GeoSettings.get_solo()


# --- Consentement ---------------------------------------------------------------------------------------------

def has_consent(user) -> bool:
    return bool(
        user is not None and user.is_authenticated
        and GeoConsent.objects.filter(user_id=user.pk, granted=True).exists()
    )


def set_consent(user, granted: bool) -> dict:
    """Accorde ou retire le consentement. Le retrait supprime les empreintes de provenance du compte."""
    with transaction.atomic():
        consent, _ = GeoConsent.objects.get_or_create(user_id=user.pk)
        if granted and not consent.granted:
            consent.granted, consent.granted_at, consent.revoked_at = True, timezone.now(), None
            consent.save()
            record_audit(user, ACTION_CONSENT_GRANTED)
        elif not granted and consent.granted:
            consent.granted, consent.revoked_at = False, timezone.now()
            consent.save()
            ProvenanceVisit.objects.filter(visitor_hash=visitor_hash(user.pk)).delete()
            record_audit(user, ACTION_CONSENT_REVOKED)
    return consent_state(user)


def consent_state(user) -> dict:
    consent = GeoConsent.objects.filter(user_id=user.pk).first()
    return {
        'granted': bool(consent and consent.granted),
        'granted_at': consent.granted_at if consent and consent.granted else None,
    }


# --- Arrondi et distance --------------------------------------------------------------------------------------

def snap_to_grid(lat: float, lng: float, grid_km: float) -> tuple:
    """Centre de la cellule de grille (~grid_km) qui contient le point."""
    lat_step = grid_km / KM_PER_DEGREE
    lat_c = (math.floor(lat / lat_step) + 0.5) * lat_step
    lng_step = grid_km / (KM_PER_DEGREE * max(math.cos(math.radians(lat_c)), 0.01))
    lng_c = (math.floor(lng / lng_step) + 0.5) * lng_step
    return round(lat_c, 5), round(lng_c, 5)


def haversine_km(lat1, lng1, lat2, lng2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def round_distance(distance_km: float, step_km: float) -> float:
    return round(round(distance_km / step_km) * step_km, 2)


def _parse_coordinate(value, low, high, field):
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = None
    if number is None or not math.isfinite(number) or not low <= number <= high:
        raise _error("Coordonnées invalides.", 'invalid_coordinates', field=field)
    return number


def set_point(actor, target_type: str, target_id, lat, lng, context=None) -> None:
    """Enregistre la position ARRONDIE de la cible. L'autorisation est faite par l'appelant (vue)."""
    cfg = get_settings()
    lat = _parse_coordinate(lat, -90, 90, 'lat')
    lng = _parse_coordinate(lng, -180, 180, 'lng')
    lat_c, lng_c = snap_to_grid(lat, lng, cfg.grid_km)
    with transaction.atomic():
        GeoPoint.objects.update_or_create(
            target_type=target_type, target_id=target_id, defaults={'lat': lat_c, 'lng': lng_c},
        )
        record_audit(actor, ACTION_POINT_SET, details=f'{target_type}:{target_id}', context=context)


def clear_point(actor, target_type: str, target_id, context=None) -> None:
    with transaction.atomic():
        GeoPoint.objects.filter(target_type=target_type, target_id=target_id).delete()
        record_audit(actor, ACTION_POINT_CLEARED, details=f'{target_type}:{target_id}', context=context)


# --- Requête « près de moi » ----------------------------------------------------------------------------------

@dataclass(frozen=True)
class NearQuery:
    lat: float
    lng: float
    radius_km: float
    step_km: float
    max_candidates: int


def is_near_coordinates(params) -> bool:
    """`near=lat,lng` (avec virgule). Une valeur sans virgule reste l'ancien `near=<commune uuid>` (proximité D)."""
    raw = params.get('near')
    return bool(raw) and ',' in raw


def parse_near(params, user) -> NearQuery:
    """Lit `near=lat,lng` et `radius_km`. Exige un consentement accordé (403 `geo_consent_required`). Les
    coordonnées vivent le temps de la requête : jamais stockées ni journalisées."""
    if not has_consent(user):
        raise _error(
            "La géolocalisation nécessite votre consentement (paramètres de localisation).",
            'geo_consent_required', status.HTTP_403_FORBIDDEN,
        )
    parts = params.get('near', '').split(',')
    if len(parts) != 2:
        raise _error("Format attendu : near=latitude,longitude.", 'invalid_coordinates', field='near')
    lat = _parse_coordinate(parts[0].strip(), -90, 90, 'near')
    lng = _parse_coordinate(parts[1].strip(), -180, 180, 'near')
    cfg = get_settings()
    raw_radius = params.get('radius_km')
    if raw_radius in (None, ''):
        radius = cfg.default_radius_km
    else:
        try:
            radius = float(raw_radius)
        except ValueError:
            radius = None
        if radius is None or not math.isfinite(radius) or radius <= 0:
            raise _error("Le rayon doit être un nombre positif.", 'invalid_radius', field='radius_km')
    radius = min(radius, cfg.max_radius_km)
    return NearQuery(lat, lng, radius, cfg.distance_step_km, cfg.max_candidates)


def nearby(target_type: str, near: NearQuery) -> dict:
    """`{id_cible: distance_km arrondie}` des cibles dans le rayon, triées par distance croissante.
    Pré-filtre par boîte englobante (ORM), distance exacte en Python (haversine)."""
    dlat = near.radius_km / KM_PER_DEGREE
    dlng = near.radius_km / (KM_PER_DEGREE * max(math.cos(math.radians(near.lat)), 0.01))
    # Les plus proches d'abord : la troncature à `max_candidates` écarte les plus lointains, pas des cibles au hasard.
    # Distance approchée (plan local, longitude pondérée par cos(lat)) : ORM seul, portable SQLite / MySQL.
    scale = math.cos(math.radians(near.lat))
    approx = ExpressionWrapper(
        (F('lat') - Value(near.lat)) * (F('lat') - Value(near.lat))
        + (F('lng') - Value(near.lng)) * (F('lng') - Value(near.lng)) * Value(scale * scale),
        output_field=FloatField())
    rows = GeoPoint.objects.filter(
        target_type=target_type, lat__gte=near.lat - dlat, lat__lte=near.lat + dlat,
        lng__gte=near.lng - dlng, lng__lte=near.lng + dlng,
    ).annotate(approx_distance=approx).order_by('approx_distance', 'target_id').values_list(
        'target_id', 'lat', 'lng')[:near.max_candidates]
    found = []
    for target_id, lat, lng in rows:
        distance = haversine_km(near.lat, near.lng, lat, lng)
        if distance <= near.radius_km:
            found.append((distance, target_id))
    found.sort(key=lambda item: (item[0], str(item[1])))
    return {target_id: round_distance(distance, near.step_km) for distance, target_id in found}


# --- Provenance -----------------------------------------------------------------------------------------------

def visitor_hash(user_id) -> str:
    return hmac.new(django_settings.SECRET_KEY.encode(), f'geo:{user_id}'.encode(), hashlib.sha256).hexdigest()


def record_visit(user, target_type: str, target_id) -> bool:
    """Enregistre la zone déclarée (commune/ville du profil) d'un visiteur ayant consenti. Un visiteur compte une
    fois par cible. Retourne vrai si une ligne a été créée."""
    if not has_consent(user) or (user.commune_id is None and user.city_id is None):
        return False
    _, created = ProvenanceVisit.objects.get_or_create(
        target_type=target_type, target_id=target_id, visitor_hash=visitor_hash(user.pk),
        defaults={'city_id': user.city_id, 'commune_id': user.commune_id},
    )
    return created


def provenance_stats(target_type: str, target_id) -> dict:
    """Provenance agrégée par commune et par ville. Une zone n'apparaît que si elle compte au moins
    `provenance_min_count` visiteurs distincts ; les autres sont omises (seul leur nombre de zones masquées
    est indiqué, jamais leur effectif)."""
    minimum = get_settings().provenance_min_count
    visits = ProvenanceVisit.objects.filter(target_type=target_type, target_id=target_id)
    by_commune, by_city = {}, {}
    for city_id, commune_id in visits.values_list('city_id', 'commune_id'):
        if commune_id is not None:
            by_commune[commune_id] = by_commune.get(commune_id, 0) + 1
        if city_id is not None:
            by_city[city_id] = by_city.get(city_id, 0) + 1

    def visible(counts, key):
        shown = [{key: zone, 'count': n} for zone, n in counts.items() if n >= minimum]
        shown.sort(key=lambda item: (-item['count'], str(item[key])))
        return shown, len(counts) - len(shown)

    communes, hidden_communes = visible(by_commune, 'commune_id')
    cities, hidden_cities = visible(by_city, 'city_id')
    return {
        'min_count': minimum, 'communes': communes, 'cities': cities,
        'hidden_zones': hidden_communes + hidden_cities,
    }
