"""Texte publié sur la page : généré côté serveur, à partir des seules données publiques (titre, date, type de contrat)
et d'un lien public. Jamais de prix, de téléphone, d'adresse ni de donnée personnelle. Un contenu sponsorisé porte
toujours la mention « Sponsorisé » (règle client 5)."""
from django.conf import settings
from django.utils import timezone
from rest_framework.exceptions import APIException

from apps.campaigns import services as campaigns_services
from apps.events import services as events_services
from apps.jobs import services as jobs_services

from .models import CONTENT_CAMPAIGN, CONTENT_EVENT, CONTENT_JOB

SPONSORED_LABEL = "Sponsorisé"
_PATHS = {CONTENT_EVENT: 'events', CONTENT_CAMPAIGN: 'campaigns', CONTENT_JOB: 'jobs'}


class ContentUnavailable(Exception):
    pass


def public_link(content_type, content_id) -> str:
    base = getattr(settings, 'SOCIAL_PUBLIC_BASE_URL', 'http://localhost:8080').rstrip('/')
    return f'{base}/{_PATHS[content_type]}/{content_id}'


def build(content_type, content_id, sponsored=False):
    """Renvoie `(message, lien)` ; lève ContentUnavailable si le contenu n'est plus public."""
    try:
        if content_type == CONTENT_EVENT:
            event = events_services.get_public_event(content_id)
            when = timezone.localtime(event.starts_at)
            text = f"Nouvel événement : {event.title} - le {when:%d/%m/%Y à %H:%M}."
        elif content_type == CONTENT_CAMPAIGN:
            campaign = campaigns_services.get_public_campaign(content_id)
            text = f"Nouvelle campagne : {campaign.title}. Découvrez-la et soutenez-la sur Connecte+."
        elif content_type == CONTENT_JOB:
            offer = jobs_services.get_public_offer(content_id)
            text = f"Offre d'emploi : {offer.title} ({offer.get_contract_type_display()})."
        else:
            raise ContentUnavailable("Type de contenu inconnu.")
    except APIException as exc:
        raise ContentUnavailable("Contenu indisponible.") from exc
    link = public_link(content_type, content_id)
    if sponsored:
        text = f'{SPONSORED_LABEL} - {text}'
    return f'{text}\n{link}', link
