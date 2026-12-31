"""Présentation publique des offres d'emploi (cartes, fiche, gestion). Partagé par les vues et par `services.py`
(accueil agrégé) ; n'importe pas `services.py`, donc aucun import circulaire."""
from django.utils import timezone

from apps.common.presentation import city_cards, iso, organization_cards

from .models import JobOffer, JobSettings

CONTRACT_LABELS = dict(JobOffer.CONTRACT_CHOICES)


def is_offer_open(offer) -> bool:
    """Offre publiée, non supprimée et dont l'échéance n'est pas passée."""
    return offer.status == JobOffer.STATUS_PUBLISHED and offer.deleted_at is None and offer.deadline > timezone.now()


def serialize_offers(request, offers, *, detail=False, management=False):
    organizations = organization_cards(request, [o.organization_id for o in offers])
    cities = city_cards([o.city_id for o in offers])
    settings_row = JobSettings.get_solo() if detail or management else None
    rows = []
    for offer in offers:
        row = {
            'id': str(offer.pk), 'title': offer.title, 'contract_type': offer.contract_type,
            'contract_type_label': CONTRACT_LABELS[offer.contract_type],
            'organization': organizations[offer.organization_id], 'city': cities.get(offer.city_id),
            'deadline': iso(offer.deadline), 'status': offer.status, 'is_open': is_offer_open(offer),
            'published_at': iso(offer.published_at),
        }
        if settings_row is not None:
            row.update({
                'description': offer.description, 'requirements_essential': offer.requirements_essential,
                'requirements_preferred': offer.requirements_preferred, 'salary_text': offer.salary_text,
                'application_form': {
                    'cv_max_mb': settings_row.cv_max_mb, 'message_max_length': settings_row.message_max_length,
                    'consent_version': settings_row.consent_version, 'consent_text': settings_row.consent_text,
                    'screening_version': offer.screening_version,
                    'screening_answer_max_length': settings_row.screening_answer_max_length,
                },
                # Fiche publique : masquées quand l'interrupteur est fermé ; la gestion lit ce qui est stocké.
                'screening_questions': (
                    offer.screening_questions if management or settings_row.screening_questions_enabled else []
                ),
            })
        if management:
            row.update({
                'applications_count': offer.applications_count, 'created_at': iso(offer.created_at),
                'updated_at': iso(offer.updated_at), 'questions_locked': offer.questions_locked,
            })
        rows.append(row)
    return rows
