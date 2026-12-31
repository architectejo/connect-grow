"""Offres d'emploi et candidatures. Toute la logique métier est ici ; les vues restent fines.

Les autres domaines sont lus par leur `services.py`. Une candidature n'est visible que du candidat et des membres
autorisés de l'organisation ; aucun rejet automatique (CDC §3.13).
"""
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone
from rest_framework import serializers, status

from apps.catalog import services as catalog_services
from apps.common.contexts import CONTEXT_ORGANIZATION, ContextDenied
from apps.common.exception_handler import CodedAPIException
from apps.common.locking import LockTargetMissing, lock_row
from apps.common.presentation import public_organization_ids
from apps.common.private_files import delete_file_after_commit, validate_pdf
from apps.common.promotion_targets import PromotionTargetInfo
from apps.common.utils import parse_uuid
from apps.identity import services as identity_services
from apps.moderation.services import is_user_restricted, record_audit
from apps.platform_core.services import publish_event

from . import screening
from .models import JobApplication, JobOffer, JobSettings
from .presenters import is_offer_open, serialize_offers

CAP_VIEW = 'job.view_internal'
CAP_CREATE = 'job.publish'  # publier : création, publication et réouverture
CAP_EDIT = 'job.edit'
CAP_WITHDRAW = 'job.withdraw'  # fermer, dépublier, supprimer
CAP_VIEW_APPLICATIONS = 'job.view_applications'  # administrateurs seulement : les CV sont des données personnelles
CAP_MANAGE_APPLICATIONS = 'job.manage_applications'

OFFER_FIELDS = (
    'title', 'contract_type', 'city_id', 'description', 'requirements_essential', 'requirements_preferred',
    'salary_text', 'deadline',
)


def get_settings() -> JobSettings:
    return JobSettings.get_solo()


def offer_not_found():
    return CodedAPIException("Offre d'emploi introuvable.", 'offer_not_found', status.HTTP_404_NOT_FOUND)


def application_not_found():
    return CodedAPIException("Candidature introuvable.", 'application_not_found', status.HTTP_404_NOT_FOUND)


def _conflict(message, code):
    return CodedAPIException(message, code, status.HTTP_409_CONFLICT)


def is_open(offer) -> bool:
    return is_offer_open(offer)


# --- Lecture publique ---------------------------------------------------------------------------------------

def public_offers(*, search=None, contract_type=None, city_id=None, organization_id=None):
    """Offres ouvertes des organisations publiques."""
    queryset = JobOffer.objects.filter(
        status=JobOffer.STATUS_PUBLISHED, deleted_at__isnull=True, deadline__gt=timezone.now(),
    )
    if search:
        queryset = queryset.filter(Q(title__icontains=search[:100]) | Q(description__icontains=search[:100]))
    if contract_type:
        queryset = queryset.filter(contract_type=contract_type)
    for field, value in (('city_id', city_id), ('organization_id', organization_id)):
        if value:
            parsed = parse_uuid(value)
            if parsed is None:
                raise serializers.ValidationError({field: ["Identifiant invalide."]})
            queryset = queryset.filter(**{field: parsed})
    # Sous-requête côté base (PERF-1) : plus de relecture de tous les employeurs à chaque appel.
    return queryset.filter(organization_id__in=identity_services.public_organization_ids_queryset()).order_by('-published_at', 'id')


def get_public_offer(offer_id) -> JobOffer:
    """Offre publiée ou fermée d'une organisation publique ; sinon le même 404."""
    offer = JobOffer.objects.filter(
        pk=offer_id, deleted_at__isnull=True,
        status__in=(JobOffer.STATUS_PUBLISHED, JobOffer.STATUS_CLOSED),
    ).first()
    if offer is None or not public_organization_ids([offer.organization_id]):
        raise offer_not_found()
    return offer


def get_promotion_targets(ids) -> dict:
    """`{id: PromotionTargetInfo}` des offres désignées, pour les promotions (ECA-08-S4). Lecture seule, nombre de
    requêtes constant ; un identifiant inconnu est absent. Promouvable : ouverte (publiée, non supprimée, échéance à
    venir) et organisation publique. Terminée sans retour : supprimée seulement (une offre fermée ou échue se rouvre)."""
    offers = list(JobOffer.objects.filter(pk__in=list(ids)))
    if not offers:
        return {}
    organization_ids = {offer.organization_id for offer in offers}
    public = public_organization_ids(organization_ids)
    summaries = identity_services.get_seller_summaries([(CONTEXT_ORGANIZATION, pk) for pk in organization_ids])

    def logo(organization_id):
        summary = summaries.get((CONTEXT_ORGANIZATION, organization_id))
        return summary.photo if summary else None

    return {
        offer.pk: PromotionTargetInfo(
            id=offer.pk, owner_context_type=CONTEXT_ORGANIZATION, owner_context_id=offer.organization_id,
            title=offer.title, image_url=logo(offer.organization_id), city_id=offer.city_id, commune_id=None,
            category_id=None, date=offer.deadline,
            is_promotable=is_offer_open(offer) and offer.organization_id in public,
            is_ended=offer.deleted_at is not None, is_removed=offer.deleted_at is not None,
        )
        for offer in offers
    }


# --- Gestion par l'organisation -----------------------------------------------------------------------------

def _authorize(user, organization_id, capability):
    identity_services.authorize_on(user, CONTEXT_ORGANIZATION, organization_id, capability)


def _authorize_any(user, organization_id, capabilities):
    """Une capacité suffit ; sinon le refus de la première."""
    denials = []
    for capability in capabilities:
        try:
            return _authorize(user, organization_id, capability)
        except ContextDenied as exc:
            denials.append(exc)
    raise denials[0]


def _with_counts(queryset):
    return queryset.annotate(
        applications_count=Count('applications', filter=~Q(applications__status=JobApplication.STATUS_WITHDRAWN)),
        # Retirées comprises : les questions restent figées (ECA-09-S2).
        questions_locked=Exists(JobApplication.objects.filter(offer=OuterRef('pk'))),
    )


def organization_offers(user, organization_id):
    _authorize(user, organization_id, CAP_VIEW)
    return _with_counts(
        JobOffer.objects.filter(organization_id=organization_id, deleted_at__isnull=True),
    ).order_by('-created_at', 'id')


def get_organization_offer(user, organization_id, offer_id, capability=CAP_VIEW) -> JobOffer:
    _authorize(user, organization_id, capability)
    return _managed_offer(organization_id, offer_id)


def _managed_offer(organization_id, offer_id) -> JobOffer:
    """Relecture SANS autorisation : réservée à un appelant qui l'a déjà contrôlée."""
    offer = _with_counts(JobOffer.objects.filter(
        pk=offer_id, organization_id=organization_id, deleted_at__isnull=True,
    )).first()
    if offer is None:
        raise offer_not_found()
    return offer


def _lock_offer(user, organization_id, offer_id, capabilities) -> JobOffer:
    """Dans une transaction : ligne verrouillée en premier (`lock_row`, ADR 0009 D9), puis autorisation refaite (une
    des `capabilities` suffit)."""
    try:
        lock_row(JobOffer, offer_id)
    except LockTargetMissing:
        raise offer_not_found() from None
    _authorize_any(user, organization_id, capabilities)
    offer = JobOffer.objects.filter(
        pk=offer_id, organization_id=organization_id, deleted_at__isnull=True,
    ).first()
    if offer is None:
        raise offer_not_found()
    return offer


def _validate_offer_data(data):
    errors = {}
    title = data.get('title')
    if title is not None and len(title) < 5:
        errors['title'] = ["L'intitulé doit compter au moins 5 caractères."]
    limit = get_settings().description_max_length
    for field in ('description', 'requirements_essential', 'requirements_preferred'):
        if len(data.get(field) or '') > limit:
            errors[field] = [f"Le texte ne doit pas dépasser {limit} caractères."]
    if data.get('city_id') and not catalog_services.city_exists(data['city_id']):
        errors['city_id'] = ["Ville inconnue."]
    if data.get('deadline') is not None and data['deadline'] <= timezone.now():
        errors['deadline'] = ["La date limite doit être dans le futur."]
    if errors:
        raise serializers.ValidationError(errors)


def _ensure_open_quota(organization_id):
    count = JobOffer.objects.filter(
        organization_id=organization_id, status=JobOffer.STATUS_PUBLISHED, deleted_at__isnull=True,
        deadline__gt=timezone.now(),
    ).count()
    if count >= get_settings().max_open_offers_per_organization:
        raise _conflict("Cette organisation a atteint le nombre maximal d'offres ouvertes.", 'open_offer_limit_reached')


def _published_event(offer):
    publish_event(
        'jobs.offer_published', aggregate_type='job_offer', aggregate_id=offer.pk,
        payload={'offer_id': str(offer.pk), 'organization_id': str(offer.organization_id)},
    )


def offer_form(user, organization_id) -> dict:
    """Réglages nécessaires au formulaire d'offre. La liste des termes refusés n'est jamais exposée."""
    _authorize_any(user, organization_id, (CAP_EDIT, CAP_CREATE))
    row = get_settings()
    return {'screening': {
        'enabled': row.screening_questions_enabled, 'max_questions': row.screening_max_questions,
        'question_max_length': row.screening_question_max_length, 'max_options': row.screening_max_options,
        'option_max_length': row.screening_option_max_length, 'guidance_text': row.screening_guidance_text,
    }}


def _screening_refusal(user, organization_id, refusal, target=None):
    """Journalise le refus (le terme réglé, jamais le texte de la question) et rend l'erreur à lever. À appeler HORS de
    la transaction refusée, sinon la trace serait annulée avec elle."""
    record_audit(
        user, 'JOB_SCREENING_TERM_REFUSED', target=target, details=', '.join(refusal.terms),
        context=(CONTEXT_ORGANIZATION, organization_id),
    )
    return serializers.ValidationError({screening.FIELD: refusal.errors})


def create_offer(user, organization_id, data) -> JobOffer:
    _authorize(user, organization_id, CAP_CREATE)
    _validate_offer_data(data)
    publish = data.get('status', JobOffer.STATUS_PUBLISHED) == JobOffer.STATUS_PUBLISHED
    try:
        questions = screening.resolve(
            get_settings(), [], data.get('screening_questions', []), has_applications=lambda: False,
        )
    except screening.TermRefused as refusal:
        raise _screening_refusal(user, organization_id, refusal) from None
    with transaction.atomic():
        _authorize(user, organization_id, CAP_CREATE)
        if publish:
            _ensure_open_quota(organization_id)
        offer = JobOffer.objects.create(
            organization_id=organization_id, created_by_id=user.pk,
            status=JobOffer.STATUS_PUBLISHED if publish else JobOffer.STATUS_DRAFT,
            published_at=timezone.now() if publish else None,
            screening_questions=questions or [], screening_version=1 if questions else 0,
            **{field: data[field] for field in OFFER_FIELDS if field in data},
        )
        record_audit(
            user, 'JOB_OFFER_CREATED', target=offer, details=f'questions={len(offer.screening_questions)}',
            context=(CONTEXT_ORGANIZATION, organization_id),
        )
        if publish:
            _published_event(offer)
    offer.applications_count = 0
    offer.questions_locked = False
    return offer


def _patch_capabilities(data, current_status):
    """Capacités exigées par une modification, TOUTES nécessaires. Règle fermée : tout ce qui n'est pas reconnu comme un
    retrait (statut seul, vers « fermée » ou « brouillon » depuis une offre publiée ou fermée) demande de modifier.
    Fermer un brouillon n'est pas un retrait : une offre fermée se lit par son adresse publique."""
    new_status = data.get('status', current_status)
    if (set(data) == {'status'} and current_status != JobOffer.STATUS_DRAFT
            and new_status in (JobOffer.STATUS_CLOSED, JobOffer.STATUS_DRAFT)):
        return (CAP_WITHDRAW,)
    publishing = new_status != current_status and (
        new_status == JobOffer.STATUS_PUBLISHED or current_status == JobOffer.STATUS_DRAFT)
    return (CAP_EDIT, CAP_CREATE) if publishing else (CAP_EDIT,)


def update_offer(user, organization_id, offer_id, data) -> JobOffer:
    entry = (CAP_EDIT, CAP_WITHDRAW)
    _authorize_any(user, organization_id, entry)
    offer = None
    try:
        with transaction.atomic():
            offer = _lock_offer(user, organization_id, offer_id, entry)
            for capability in _patch_capabilities(data, offer.status):  # le geste, d'après le statut relu sous le verrou
                _authorize(user, organization_id, capability)
            # Un champ inchangé (formulaire renvoyé en entier) n'est pas revalidé.
            changes = {
                field: data[field] for field in OFFER_FIELDS
                if field in data and data[field] != getattr(offer, field)
            }
            _validate_offer_data(changes)
            questions = None
            if 'screening_questions' in data:  # comparées, gelées et enregistrées sous le verrou de l'offre
                questions = screening.resolve(
                    get_settings(), offer.screening_questions, data['screening_questions'],
                    has_applications=offer.applications.exists,
                )
            new_status = data.get('status', offer.status)
            publishing = new_status == JobOffer.STATUS_PUBLISHED and offer.status != JobOffer.STATUS_PUBLISHED
            if publishing:
                if changes.get('deadline', offer.deadline) <= timezone.now():
                    raise serializers.ValidationError({'deadline': ["La date limite doit être dans le futur."]})
                _ensure_open_quota(organization_id)
            if new_status == JobOffer.STATUS_DRAFT and offer.status != new_status and offer.applications.exists():
                raise _conflict("Cette offre a des candidatures : fermez-la plutôt.", 'offer_has_applications')
            for field, value in changes.items():
                setattr(offer, field, value)
            if questions is not None:
                offer.screening_questions = questions
                offer.screening_version += 1
            offer.status = new_status
            if publishing:
                offer.published_at = timezone.now()
            offer.save()
            record_audit(
                user, 'JOB_OFFER_UPDATED', target=offer,
                details=f'status={offer.status} questions={len(offer.screening_questions)}',
                context=(CONTEXT_ORGANIZATION, organization_id),
            )
            if publishing:
                _published_event(offer)
    except screening.TermRefused as refusal:
        raise _screening_refusal(user, organization_id, refusal, target=offer) from None
    return _managed_offer(organization_id, offer_id)


def delete_offer(user, organization_id, offer_id) -> None:
    """Corbeille : l'offre disparaît, les candidats gardent leur historique."""
    _authorize(user, organization_id, CAP_WITHDRAW)
    with transaction.atomic():
        offer = _lock_offer(user, organization_id, offer_id, (CAP_WITHDRAW,))
        offer.deleted_at = timezone.now()
        offer.status = JobOffer.STATUS_CLOSED
        offer.save(update_fields=['deleted_at', 'status', 'updated_at'])
        record_audit(user, 'JOB_OFFER_DELETED', target=offer, context=(CONTEXT_ORGANIZATION, organization_id))
        publish_event(
            'jobs.offer_removed', aggregate_type='job_offer', aggregate_id=offer.pk,
            payload={'offer_id': str(offer.pk)},
        )


# --- Candidatures -------------------------------------------------------------------------------------------

def _already_applied():
    return _conflict("Vous avez déjà postulé à cette offre.", 'already_applied')


def apply(user, offer_id, *, cv, message='', consent=False) -> JobApplication:
    offer = get_public_offer(offer_id)
    if not is_open(offer):
        raise _conflict("Cette offre n'accepte plus de candidatures.", 'offer_closed')
    if is_user_restricted(user.pk):
        raise CodedAPIException(
            "Votre compte ne permet pas cette action.", 'account_restricted', status.HTTP_403_FORBIDDEN,
        )
    if (CONTEXT_ORGANIZATION, offer.organization_id) in identity_services.get_user_context_roles(user.pk):
        raise CodedAPIException(
            "Vous ne pouvez pas postuler dans votre propre organisation.", 'cannot_apply_own_organization',
        )
    settings_row = get_settings()
    errors = {}
    if not consent:
        errors['consent'] = ["Votre consentement est nécessaire pour envoyer la candidature."]
    if len(message) > settings_row.message_max_length:
        errors['message'] = [f"Le message ne doit pas dépasser {settings_row.message_max_length} caractères."]
    try:
        validate_pdf(cv, settings_row.cv_max_mb)
    except serializers.ValidationError as exc:
        errors['cv'] = exc.detail
    if errors:
        raise serializers.ValidationError(errors)

    now = timezone.now()
    try:
        with transaction.atomic():
            lock_row(JobOffer, offer.pk)  # sérialise les candidatures d'une même offre (ADR 0009 D9)
            application = JobApplication.objects.filter(
                offer=offer, candidate_id=user.pk,
            ).first()
            if application is not None and application.status != JobApplication.STATUS_WITHDRAWN:
                raise _already_applied()
            recent = JobApplication.objects.filter(
                candidate_id=user.pk, applied_at__gt=now - timedelta(hours=24),
            ).count()
            if recent >= settings_row.max_applications_per_day:
                raise CodedAPIException(
                    "Vous avez atteint le nombre maximal de candidatures pour aujourd'hui.",
                    'application_limit_reached', status.HTTP_429_TOO_MANY_REQUESTS,
                )
            if application is None:
                application = JobApplication(offer=offer, candidate_id=user.pk)
            application.message = message
            application.status = JobApplication.STATUS_RECEIVED
            application.status_changed_at = None
            application.applied_at = now
            application.consent_at = now
            application.consent_version = settings_row.consent_version
            application.cv = cv
            application.save()
            publish_event(
                'jobs.application_received', aggregate_type='job_offer', aggregate_id=offer.pk,
                payload={'offer_id': str(offer.pk), 'application_id': str(application.pk)},
            )
    except IntegrityError:  # double envoi simultané
        raise _already_applied()
    return application


def my_applications(user_id):
    return JobApplication.objects.filter(candidate_id=user_id).select_related('offer').order_by('-applied_at', 'id')


def get_my_application(user_id, offer_id) -> JobApplication:
    application = my_applications(user_id).filter(offer_id=offer_id).first()
    if application is None:
        raise application_not_found()
    return application


def withdraw(user, application_id) -> JobApplication:
    """Retrait par le candidat : CV et message effacés (minimisation). Idempotent."""
    with transaction.atomic():
        try:
            lock_row(JobApplication, application_id)
        except LockTargetMissing:
            raise application_not_found() from None
        application = my_applications(user.pk).filter(pk=application_id).first()
        if application is None:
            raise application_not_found()
        if application.status != JobApplication.STATUS_WITHDRAWN:
            delete_file_after_commit(application.cv)
            application.cv = ''
            application.message = ''
            application.status = JobApplication.STATUS_WITHDRAWN
            application.status_changed_at = timezone.now()
            application.save()
    return application


def offer_applications(user, organization_id, offer_id, status_filter=None):
    offer = get_organization_offer(user, organization_id, offer_id, CAP_VIEW_APPLICATIONS)
    queryset = offer.applications.exclude(status=JobApplication.STATUS_WITHDRAWN)
    if status_filter:
        queryset = queryset.filter(status=status_filter)
    return queryset.order_by('-applied_at', 'id')


def _recruiter_application(user, application_id, capability) -> JobApplication:
    """Candidature vue par un recruteur autorisé ; tout autre compte reçoit le même 404."""
    application = JobApplication.objects.select_related('offer').filter(pk=application_id).first()
    if application is None or application.offer.deleted_at is not None:
        raise application_not_found()
    try:
        _authorize(user, application.offer.organization_id, capability)
    except ContextDenied:
        raise application_not_found()
    return application


def set_application_status(user, application_id, new_status) -> JobApplication:
    """Même verrou que `withdraw` : un retrait simultané du candidat n'est jamais écrasé."""
    _recruiter_application(user, application_id, CAP_MANAGE_APPLICATIONS)  # non autorisé : aucun verrou pris
    with transaction.atomic():
        try:
            lock_row(JobApplication, application_id)
        except LockTargetMissing:
            raise application_not_found() from None
        # État et droits relus sous le verrou.
        application = _recruiter_application(user, application_id, CAP_MANAGE_APPLICATIONS)
        if application.status == JobApplication.STATUS_WITHDRAWN:
            raise _conflict("Cette candidature a été retirée par le candidat.", 'application_withdrawn')
        if application.status != new_status:
            old = application.status
            application.status = new_status
            application.status_changed_at = timezone.now()
            application.save(update_fields=['status', 'status_changed_at', 'updated_at'])
            record_audit(
                user, 'JOB_APPLICATION_STATUS_CHANGED', target=application, details=f'{old} -> {new_status}',
                context=(CONTEXT_ORGANIZATION, application.offer.organization_id),
            )
            publish_event(
                'jobs.application_status_changed', aggregate_type='job_application', aggregate_id=application.pk,
                payload={'application_id': str(application.pk), 'status': new_status},
            )
    return application


def get_cv_for_download(user, application_id) -> JobApplication:
    """Le candidat, ou un recruteur autorisé (consultation journalisée)."""
    application = JobApplication.objects.filter(pk=application_id, candidate_id=user.pk).first()
    if application is None:
        application = _recruiter_application(user, application_id, CAP_VIEW_APPLICATIONS)
        if application.cv:
            record_audit(
                user, 'JOB_CV_DOWNLOADED', target=application,
                context=(CONTEXT_ORGANIZATION, application.offer.organization_id),
            )
    if not application.cv:
        raise application_not_found()
    return application


def candidate_names(applications) -> dict:
    return identity_services.get_full_names([row.candidate_id for row in applications])


# --- Purge (événement `identity.seller_context_removed`) ----------------------------------------------------

def purge_account(user_id) -> int:
    """Compte supprimé : ses candidatures et ses CV sont effacés. Idempotent."""
    parsed = parse_uuid(user_id)
    if parsed is None:
        return 0
    with transaction.atomic():
        deleted, _ = JobApplication.objects.filter(candidate_id=parsed).delete()
    return deleted


# --- Démonstration --------------------------------------------------------------------------------------------

def find_offer_id(organization_id, title):
    return JobOffer.objects.filter(organization_id=organization_id, title=title).values_list('pk', flat=True).first()


def has_application(user_id, offer_id) -> bool:
    return JobApplication.objects.filter(candidate_id=user_id, offer_id=offer_id).exists()


# --- Accueil public agrégé (PERF-1b) -------------------------------------------------------------------------

def public_home_offers(request, limit: int) -> list:
    """Offres d'emploi ouvertes (même liste que `GET jobs/offers/`), cartes sérialisées par lot."""
    return serialize_offers(request, list(public_offers()[:limit]))
