"""Appels d'offres et soumissions scellées. Toute la logique métier est ici ; les vues restent fines.

SCELLEMENT : tout accès de l'émetteur au contenu des soumissions passe par `_ensure_unsealed`. La date limite ne
peut qu'être repoussée, tant que l'appel est ouvert : on ne l'avance jamais pour ouvrir les plis.
"""
import secrets
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import serializers, status

from apps.catalog import services as catalog_services
from apps.common.contexts import CONTEXT_ORGANIZATION, CONTEXT_PROVIDER, ContextDenied
from apps.common.exception_handler import CodedAPIException
from apps.common.locking import LockTargetMissing, lock_row
from apps.common.presentation import iso, public_organization_ids
from apps.common.private_files import validate_pdf
from apps.common.utils import parse_uuid
from apps.identity import services as identity_services
from apps.moderation.services import has_audit_since, record_audit
from apps.platform_core.services import publish_event

from . import crypto
from .files import delete_after_commit, save_durably
from .models import Tender, TenderSettings, TenderSubmission

DECRYPT_FAILED_AUDIT_WINDOW_SECONDS = 60
SUBMISSION_UNREADABLE = 'submission_unreadable'

CAP_LIST = 'offer.view_internal'
CAP_MANAGE = 'contact.manage_channels'  # administrateurs seulement (engagement de l'organisation)

TENDER_FIELDS = (
    'title', 'category_id', 'city_id', 'description', 'conditions', 'submission_mode', 'offline_instructions',
    'closes_at',
)
BIDDER_TYPES = (CONTEXT_ORGANIZATION, CONTEXT_PROVIDER)


def get_settings() -> TenderSettings:
    return TenderSettings.get_solo()


def tender_not_found():
    return CodedAPIException("Appel d'offres introuvable.", 'tender_not_found', status.HTTP_404_NOT_FOUND)


def submission_not_found():
    return CodedAPIException("Soumission introuvable.", 'submission_not_found', status.HTTP_404_NOT_FOUND)


def _conflict(message, code):
    return CodedAPIException(message, code, status.HTTP_409_CONFLICT)


def submission_unreadable():
    return CodedAPIException(
        "Cette soumission est momentanément illisible. Réessayez plus tard ou contactez le support.",
        SUBMISSION_UNREADABLE, status.HTTP_503_SERVICE_UNAVAILABLE,
    )


def _closed_conflict():
    return _conflict("La date limite de cet appel d'offres est passée.", 'tender_closed')


def _cancelled_conflict():
    return _conflict("Cet appel d'offres est annulé.", 'tender_cancelled')


def is_past_deadline(tender) -> bool:
    return tender.closes_at <= timezone.now()


def effective_status(tender) -> str:
    if tender.status == Tender.STATUS_PUBLISHED and is_past_deadline(tender):
        return Tender.STATUS_CLOSED
    return tender.status


def is_sealed(tender) -> bool:
    """Scellé tant que la date limite n'est pas passée, et pour toujours si annulé avant ouverture."""
    if tender.status == Tender.STATUS_CANCELLED and tender.opened_at is None:
        return True
    return not is_past_deadline(tender)


# --- Lecture publique ---------------------------------------------------------------------------------------

def public_tenders(*, search=None, category_id=None, city_id=None, organization_id=None, include_closed=False):
    if include_closed:
        queryset = Tender.objects.exclude(status=Tender.STATUS_CANCELLED)
    else:
        queryset = Tender.objects.filter(status=Tender.STATUS_PUBLISHED, closes_at__gt=timezone.now())
    if search:
        term = search[:100]
        queryset = queryset.filter(
            Q(reference__icontains=term) | Q(title__icontains=term) | Q(description__icontains=term),
        )
    for field, value in (('category_id', category_id), ('city_id', city_id), ('organization_id', organization_id)):
        if value:
            parsed = parse_uuid(value)
            if parsed is None:
                raise serializers.ValidationError({field: ["Identifiant invalide."]})
            queryset = queryset.filter(**{field: parsed})
    # Sous-requête côté base (PERF-1) : plus de relecture de tous les émetteurs à chaque appel.
    return queryset.filter(organization_id__in=identity_services.public_organization_ids_queryset()).order_by('-created_at', 'id')


def get_public_tender(tender_id) -> Tender:
    tender = Tender.objects.filter(pk=tender_id).first()
    if tender is None or not public_organization_ids([tender.organization_id]):
        raise tender_not_found()
    return tender


def bidder_names(submissions) -> dict:
    """Noms publics des soumissionnaires, par identifiant de soumission."""
    keys = [(s.bidder_context_type, s.bidder_context_id) for s in submissions]
    summaries = identity_services.get_seller_summaries(keys)
    result = {}
    for submission, key in zip(submissions, keys):
        summary = summaries.get(key)
        result[submission.pk] = summary.display_name if summary else "Compte supprimé"
    return result


def winner_names(tenders) -> dict:
    """Attributaire publié, par appel (seulement si l'émetteur l'a choisi)."""
    ids = [t.awarded_submission_id for t in tenders if t.publish_winner and t.awarded_submission_id]
    submissions = list(TenderSubmission.objects.filter(pk__in=ids))
    names = bidder_names(submissions)
    return {s.tender_id: names[s.pk] for s in submissions}


# --- Gestion par l'émetteur ---------------------------------------------------------------------------------

def _authorize(user, organization_id, capability):
    identity_services.authorize_on(user, CONTEXT_ORGANIZATION, organization_id, capability)


def _with_counts(queryset):
    return queryset.annotate(submissions_count=Count('submissions'))


def organization_tenders(user, organization_id):
    _authorize(user, organization_id, CAP_LIST)
    return _with_counts(Tender.objects.filter(organization_id=organization_id)).order_by('-created_at', 'id')


def get_organization_tender(user, organization_id, tender_id, capability=CAP_LIST) -> Tender:
    _authorize(user, organization_id, capability)
    tender = _with_counts(Tender.objects.filter(pk=tender_id, organization_id=organization_id)).first()
    if tender is None:
        raise tender_not_found()
    return tender


def _lock_managed(user, organization_id, tender_id) -> Tender:
    """Dans une transaction : ligne verrouillée en premier (`lock_row`, ADR 0009 D9), puis autorisation refaite."""
    try:
        lock_row(Tender, tender_id)
    except LockTargetMissing:
        raise tender_not_found() from None
    _authorize(user, organization_id, CAP_MANAGE)
    tender = Tender.objects.filter(pk=tender_id, organization_id=organization_id).first()
    if tender is None:
        raise tender_not_found()
    return tender


def _validate_tender_data(data):
    errors = {}
    settings_row = get_settings()
    if data.get('title') is not None and len(data['title']) < 5:
        errors['title'] = ["L'objet doit compter au moins 5 caractères."]
    for field in ('description', 'conditions'):
        if len(data.get(field) or '') > settings_row.description_max_length:
            errors[field] = [f"Le texte ne doit pas dépasser {settings_row.description_max_length} caractères."]
    if data.get('city_id') and not catalog_services.city_exists(data['city_id']):
        errors['city_id'] = ["Ville inconnue."]
    if data.get('category_id') and not catalog_services.category_exists(data['category_id']):
        errors['category_id'] = ["Catégorie inconnue."]
    closes_at = data.get('closes_at')
    if closes_at is not None and closes_at < timezone.now() + timedelta(minutes=settings_row.min_open_minutes):
        errors['closes_at'] = [
            f"La date limite doit être au moins {settings_row.min_open_minutes} minutes après maintenant."
        ]
    if errors:
        raise serializers.ValidationError(errors)


def _check_offline_instructions(mode, instructions):
    if mode == Tender.MODE_OFFLINE and not instructions:
        raise serializers.ValidationError({'offline_instructions': ["Indiquez comment déposer une offre."]})


def _reference_taken():
    return _conflict("Cette référence est déjà utilisée.", 'reference_taken')


def create_tender(user, organization_id, data) -> Tender:
    _authorize(user, organization_id, CAP_MANAGE)
    _validate_tender_data(data)
    _check_offline_instructions(data.get('submission_mode'), data.get('offline_instructions'))
    reference = data['reference'].strip().upper()
    try:
        with transaction.atomic():
            _authorize(user, organization_id, CAP_MANAGE)
            if Tender.objects.filter(organization_id=organization_id, reference=reference).exists():
                raise _reference_taken()
            tender = Tender.objects.create(
                organization_id=organization_id, created_by_id=user.pk, reference=reference,
                **{field: data[field] for field in TENDER_FIELDS if field in data},
            )
            record_audit(user, 'TENDER_PUBLISHED', target=tender, context=(CONTEXT_ORGANIZATION, organization_id))
            publish_event(
                'tenders.tender_published', aggregate_type='tender', aggregate_id=tender.pk,
                payload={'tender_id': str(tender.pk), 'organization_id': str(organization_id)},
            )
    except IntegrityError:
        raise _reference_taken()
    tender.submissions_count = 0
    return tender


def update_tender(user, organization_id, tender_id, data) -> Tender:
    _authorize(user, organization_id, CAP_MANAGE)
    with transaction.atomic():
        tender = _lock_managed(user, organization_id, tender_id)
        if tender.status == Tender.STATUS_CANCELLED:
            raise _cancelled_conflict()
        if tender.status != Tender.STATUS_PUBLISHED or is_past_deadline(tender):
            raise _closed_conflict()
        changes = {
            field: data[field] for field in TENDER_FIELDS
            if field in data and data[field] != getattr(tender, field)
        }
        if 'closes_at' in changes and changes['closes_at'] < tender.closes_at:
            raise serializers.ValidationError({'closes_at': ["La date limite ne peut qu'être repoussée."]})
        if set(changes) - {'closes_at'} and tender.submissions.exists():
            raise _conflict(
                "Des soumissions existent : seule la date limite peut être repoussée.", 'tender_has_submissions',
            )
        _validate_tender_data(changes)
        _check_offline_instructions(
            changes.get('submission_mode', tender.submission_mode),
            changes.get('offline_instructions', tender.offline_instructions),
        )
        if changes:
            old_closes_at = tender.closes_at
            for field, value in changes.items():
                setattr(tender, field, value)
            tender.save()
            details = ', '.join(sorted(changes))
            if 'closes_at' in changes:
                details += f' (date limite {iso(old_closes_at)} -> {iso(tender.closes_at)})'
            record_audit(
                user, 'TENDER_UPDATED', target=tender, details=details,
                context=(CONTEXT_ORGANIZATION, organization_id),
            )
    return get_organization_tender(user, organization_id, tender_id)


def cancel_tender(user, organization_id, tender_id) -> Tender:
    _authorize(user, organization_id, CAP_MANAGE)
    with transaction.atomic():
        tender = _lock_managed(user, organization_id, tender_id)
        if tender.status == Tender.STATUS_CANCELLED:
            raise _cancelled_conflict()
        if tender.status == Tender.STATUS_AWARDED:
            raise _conflict("Cet appel d'offres est déjà attribué.", 'tender_already_awarded')
        tender.status = Tender.STATUS_CANCELLED
        tender.save(update_fields=['status', 'updated_at'])
        record_audit(user, 'TENDER_CANCELLED', target=tender, context=(CONTEXT_ORGANIZATION, organization_id))
    return get_organization_tender(user, organization_id, tender_id)


def open_submissions(tender_id, actor=None) -> bool:
    """Ouverture des plis, une seule fois, journalisée (`actor` nul : tâche planifiée). Sans effet avant la date
    limite et pour un appel annulé."""
    now = timezone.now()
    with transaction.atomic():
        opened = Tender.objects.filter(pk=tender_id, opened_at__isnull=True, closes_at__lte=now).exclude(
            status=Tender.STATUS_CANCELLED,
        ).update(opened_at=now, updated_at=now)
        if not opened:
            return False
        tender = _with_counts(Tender.objects.filter(pk=tender_id)).get()
        record_audit(
            actor, 'TENDER_SUBMISSIONS_OPENED', target=tender, details=f'soumissions={tender.submissions_count}',
            context=(CONTEXT_ORGANIZATION, tender.organization_id),
        )
        publish_event(
            'tenders.submissions_opened', aggregate_type='tender', aggregate_id=tender.pk,
            payload={'tender_id': str(tender.pk), 'organization_id': str(tender.organization_id)},
        )
    return True


def open_due_tenders() -> int:
    due = Tender.objects.filter(opened_at__isnull=True, closes_at__lte=timezone.now()).exclude(
        status=Tender.STATUS_CANCELLED,
    ).values_list('pk', flat=True)
    return sum(1 for pk in list(due) if open_submissions(pk))


def _ensure_unsealed(tender, submissions_count):
    if tender.status == Tender.STATUS_CANCELLED and tender.opened_at is None:
        raise _cancelled_conflict()
    if not is_past_deadline(tender):
        raise CodedAPIException(
            "Les soumissions sont scellées jusqu'à la clôture.", 'submissions_sealed', status.HTTP_403_FORBIDDEN,
            extra={'submissions_count': submissions_count, 'closes_at': iso(tender.closes_at)},
        )


def received_submissions(user, organization_id, tender_id):
    """`(tender, soumissions)` pour l'émetteur, après la clôture seulement."""
    tender = get_organization_tender(user, organization_id, tender_id, CAP_MANAGE)
    _ensure_unsealed(tender, tender.submissions_count)
    open_submissions(tender.pk, actor=user)
    return tender, TenderSubmission.objects.filter(tender_id=tender.pk).order_by('submitted_at', 'id')


def award(user, organization_id, tender_id, submission_id, publish_winner=False) -> Tender:
    _authorize(user, organization_id, CAP_MANAGE)
    with transaction.atomic():
        tender = _lock_managed(user, organization_id, tender_id)
        if tender.status == Tender.STATUS_CANCELLED:
            raise _cancelled_conflict()
        if tender.status == Tender.STATUS_AWARDED:
            raise _conflict("Cet appel d'offres est déjà attribué.", 'tender_already_awarded')
        if not is_past_deadline(tender):
            raise _conflict("L'attribution n'est possible qu'après la clôture.", 'tender_not_closed')
        if not tender.submissions.filter(pk=submission_id).exists():
            raise submission_not_found()
        open_submissions(tender.pk, actor=user)
        tender.refresh_from_db()
        tender.status = Tender.STATUS_AWARDED
        tender.awarded_submission_id = submission_id
        tender.publish_winner = publish_winner
        tender.save(update_fields=['status', 'awarded_submission_id', 'publish_winner', 'updated_at'])
        record_audit(
            user, 'TENDER_AWARDED', target=tender, details=f'soumission={submission_id}',
            context=(CONTEXT_ORGANIZATION, organization_id),
        )
    return get_organization_tender(user, organization_id, tender_id)


# --- Soumissionnaire ----------------------------------------------------------------------------------------

def authorize_bidder(ctx):
    """Le soumissionnaire est le contexte actif : organisation (administrateurs) ou prestataire."""
    if ctx.type not in BIDDER_TYPES:
        raise CodedAPIException(
            "Agissez au nom d'une organisation ou d'un profil de prestataire pour soumissionner.",
            'bidder_context_required',
        )
    identity_services.authorize(ctx, CAP_MANAGE)


def _belongs_to_publisher(user_id, tender) -> bool:
    return (CONTEXT_ORGANIZATION, tender.organization_id) in identity_services.get_user_context_roles(user_id)


def my_submissions(user, ctx):
    """Soumissions du contexte actif. Un membre de l'émetteur ne voit pas une offre encore scellée, même par un autre
    de ses contextes."""
    authorize_bidder(ctx)
    queryset = TenderSubmission.objects.filter(
        bidder_context_type=ctx.type, bidder_context_id=ctx.id,
    ).select_related('tender').order_by('-submitted_at', 'id')
    published_by_mine = [
        context_id for kind, context_id in identity_services.get_user_context_roles(user.pk)
        if kind == CONTEXT_ORGANIZATION
    ]
    if published_by_mine:
        queryset = queryset.exclude(
            Q(tender__organization_id__in=published_by_mine)
            & (Q(tender__closes_at__gt=timezone.now())
               | Q(tender__status=Tender.STATUS_CANCELLED, tender__opened_at__isnull=True)),
        )
    return queryset


def get_my_submission(user, ctx, tender_id) -> TenderSubmission:
    submission = my_submissions(user, ctx).filter(tender_id=tender_id).first()
    if submission is None:
        raise submission_not_found()
    return submission


def _lock_open_tender(tender_id) -> Tender:
    lock_row(Tender, tender_id)
    tender = Tender.objects.get(pk=tender_id)
    if tender.status == Tender.STATUS_CANCELLED:
        raise _cancelled_conflict()
    if tender.status != Tender.STATUS_PUBLISHED or is_past_deadline(tender):
        raise _closed_conflict()
    return tender


def _discard_file(submission, name):
    storage = submission._meta.get_field('document').storage
    if name:
        storage.delete(name)


def bidder_of(submission) -> str:
    return crypto.bidder_label(submission.bidder_context_type, submission.bidder_context_id)


def _seal_into(submission, amount, currency, note, document) -> str:
    """Chiffre le contenu et le PDF de `submission` (nouvelle clé de données à chaque dépôt) ; renvoie le nom du
    fichier chiffré écrit (nom renvoyé par le stockage, fichier forcé sur disque et relu avant que la ligne ne le
    référence).

    La base et le stockage privé ne reçoivent jamais le clair. En revanche, le PDF reçu transite en clair hors de
    l'application avant d'arriver ici : au-delà de `FILE_UPLOAD_MAX_MEMORY_SIZE` (2,5 Mo par défaut), Django l'écrit
    dans un fichier temporaire (`TemporaryFileUploadHandler`, répertoire `FILE_UPLOAD_TEMP_DIR` ou celui du système),
    effacé en fin de requête sans réécriture ; Nginx peut aussi tamponner le corps de la requête sur disque
    (`client_body_temp_path`). Consigne d'exploitation (ADR 0013, Limites) : ces répertoires sur tmpfs."""
    document.seek(0)
    pdf_bytes = document.read()
    dek = crypto.new_dek()
    bidder = bidder_of(submission)
    submission.wrapped_dek, submission.key_version = crypto.wrap_dek(dek, submission.pk)
    submission.payload_enc = crypto.seal_payload(
        dek, submission.pk, submission.tender_id, bidder, amount=amount, currency=currency, note=note,
    )
    encrypted = crypto.seal_file(dek, submission.pk, submission.tender_id, bidder, pdf_bytes)
    field = submission._meta.get_field('document')
    saved = save_durably(
        field.storage, field.generate_filename(submission, 'offre.enc'), encrypted, max_length=field.max_length,
    )  # nom généré par `bid_upload_to`, éventuellement modifié par le stockage
    submission.document = saved
    return saved


# Échecs de déchiffrement : une action d'audit par usage, pour dédoublonner sur (acteur, cible, usage) avec
# `has_audit_since`. Le détail porte l'usage et la CAUSE (`legacy` : ligne non chiffrée ; `cle` : la clé de données ne
# se désenveloppe pas : clé maître absente, inconnue ou différente, enveloppe altérée ou recopiée d'une autre ligne ;
# `etiquette` : contenu ou fichier altéré, ou lié à une autre ligne). La cause ne figure que dans l'audit : l'API répond
# toujours le même `submission_unreadable`, sans détail.
DECRYPT_FAILED_ACTIONS = {
    'own': 'TENDER_DECRYPT_FAILED_OWN',
    'received': 'TENDER_DECRYPT_FAILED_RECEIVED',
    'document': 'TENDER_DECRYPT_FAILED_DOCUMENT',
}
CAUSE_LEGACY, CAUSE_KEY, CAUSE_TAG = 'legacy', 'cle', 'etiquette'


def _decryption_failed(submission, purpose, actor, cause):
    """Une entrée d'audit au plus par (acteur, soumission, usage) et par minute (évite le bruit d'une page rechargée,
    sans masquer l'échec d'un autre lecteur ou d'un autre usage)."""
    action = DECRYPT_FAILED_ACTIONS[purpose]
    actor_id = actor.pk if actor is not None else None
    since = timezone.now() - timedelta(seconds=DECRYPT_FAILED_AUDIT_WINDOW_SECONDS)
    if not has_audit_since(actor_id, action, submission.pk, since):
        record_audit(actor, action, target=submission, details=f'usage={purpose} cause={cause}')
    return submission_unreadable()


def _data_key(submission, purpose, actor) -> bytes:
    if not submission.wrapped_dek:  # ligne non chiffrée : encrypt_tender_submissions à lancer
        raise _decryption_failed(submission, purpose, actor, CAUSE_LEGACY)
    try:
        return crypto.unwrap_dek(submission.wrapped_dek, submission.key_version, submission.pk)
    except (crypto.DecryptionError, crypto.EncryptionConfigError):
        raise _decryption_failed(submission, purpose, actor, CAUSE_KEY) from None


CONTENT_PURPOSES = ('own', 'received')


def read_submission_content(submission, purpose, actor=None) -> dict:
    """POINT D'ENTRÉE UNIQUE du déchiffrement du contenu : `{amount (Decimal), currency, note}`. À n'appeler qu'après
    les contrôles de scellement. `actor` : utilisateur lecteur (nul : traitement système). Échec : audit
    `TENDER_DECRYPT_FAILED_<USAGE>` (sans contenu) et 503 `submission_unreadable`."""
    if purpose not in CONTENT_PURPOSES:
        raise ValueError("Usage de lecture inconnu.")
    dek = _data_key(submission, purpose, actor)
    try:
        return crypto.open_payload(dek, submission.pk, submission.tender_id, bidder_of(submission), submission.payload_enc)
    except crypto.DecryptionError:
        raise _decryption_failed(submission, purpose, actor, CAUSE_TAG) from None


def open_document(submission, actor=None) -> bytes:
    """Octets du PDF déchiffré (mémoire seulement). `FileNotFoundError` si le fichier manque. Même réserve que
    `read_submission_content` : après les contrôles d'accès."""
    dek = _data_key(submission, 'document', actor)
    with submission.document.storage.open(submission.document.name, 'rb') as handle:
        blob = handle.read()
    try:
        return crypto.open_file(dek, submission.pk, submission.tender_id, bidder_of(submission), blob)
    except crypto.DecryptionError:
        raise _decryption_failed(submission, 'document', actor, CAUSE_TAG) from None


def _read_or_none(submission, purpose, actor):
    """Contenu, ou `None` si la soumission est illisible (l'échec est journalisé par ligne). Toute autre erreur
    remonte : seule `submission_unreadable` dégrade la ligne."""
    try:
        return read_submission_content(submission, purpose, actor)
    except CodedAPIException as exc:
        if exc.get_codes() != SUBMISSION_UNREADABLE:
            raise
        return None


def own_contents(user, submissions) -> dict:
    """Contenus déchiffrés des soumissions du soumissionnaire (accusé de réception), par identifiant ; `None` pour une
    soumission illisible (la liste n'échoue pas)."""
    return {s.pk: _read_or_none(s, 'own', user) for s in submissions}


def received_contents(user, tender, submissions) -> dict:
    """Contenus déchiffrés pour l'émetteur (après la clôture, contrôle fait par `received_submissions`) ; journalisé.
    `None` pour une soumission illisible."""
    contents = {s.pk: _read_or_none(s, 'received', user) for s in submissions}
    readable = sum(1 for content in contents.values() if content is not None)
    if readable:
        record_audit(
            user, 'TENDER_SUBMISSIONS_READ', target=tender, details=f'plis={readable}',
            context=(CONTEXT_ORGANIZATION, tender.organization_id),
        )
    return contents


def submit(user, ctx, tender_id, *, amount, currency, document, note=''):
    """Dépôt ou remplacement avant la clôture. Renvoie `(soumission, créée)`. La trace d'audit ne contient ni le
    soumissionnaire ni le montant : le journal est lisible dans le back-office avant l'ouverture."""
    authorize_bidder(ctx)
    tender = get_public_tender(tender_id)
    if _belongs_to_publisher(user.pk, tender):
        raise CodedAPIException("Vous ne pouvez pas répondre à votre propre appel d'offres.", 'own_tender')
    if tender.status == Tender.STATUS_PUBLISHED and tender.submission_mode == Tender.MODE_OFFLINE:
        raise _conflict("Cet appel d'offres se dépose hors de la plateforme.", 'offline_submission_only')
    settings_row = get_settings()
    errors, digest = {}, ''
    if len(note) > settings_row.note_max_length:
        errors['note'] = [f"La note ne doit pas dépasser {settings_row.note_max_length} caractères."]
    try:
        digest = validate_pdf(document, settings_row.document_max_mb)
    except serializers.ValidationError as exc:
        errors['document'] = exc.detail
    try:
        with transaction.atomic():
            tender = _lock_open_tender(tender.pk)  # l'état prime sur les erreurs de champ
            if errors:
                raise serializers.ValidationError(errors)
            submission = TenderSubmission.objects.filter(
                tender=tender, bidder_context_type=ctx.type, bidder_context_id=ctx.id,
            ).first()
            created = submission is None
            if created:
                submission = TenderSubmission(
                    tender=tender, bidder_context_type=ctx.type, bidder_context_id=ctx.id,
                    receipt_reference=f'SOU-{secrets.token_hex(5).upper()}',
                )
            else:  # ancien fichier effacé après validation, sans faire échouer un dépôt déjà enregistré
                delete_after_commit(submission.document.storage, submission.document.name)
            submission.submitted_by_id = user.pk
            submission.document_sha256 = digest
            submission.submitted_at = timezone.now()
            new_name = _seal_into(submission, amount, currency, note, document)
            try:
                submission.save()
                record_audit(
                    None, 'TENDER_SUBMISSION_RECEIVED' if created else 'TENDER_SUBMISSION_REPLACED', target=tender,
                )
            except Exception:
                _discard_file(submission, new_name)  # la transaction est annulée : pas de fichier orphelin
                raise
    except IntegrityError:
        raise _conflict("Une soumission est déjà en cours d'enregistrement. Réessayez.", 'submission_conflict')
    return submission, created


def withdraw_submission(user, ctx, tender_id) -> None:
    submission = get_my_submission(user, ctx, tender_id)
    with transaction.atomic():
        tender = _lock_open_tender(submission.tender_id)
        record_audit(None, 'TENDER_SUBMISSION_WITHDRAWN', target=tender)
        submission.delete()


def _authorize_download(user, submission_id):
    """Contrôles d'accès au document : `(soumission, contexte d'audit)`. Le soumissionnaire, ou l'émetteur après la
    clôture."""
    submission = TenderSubmission.objects.select_related('tender').filter(pk=submission_id).first()
    if submission is None:
        raise submission_not_found()
    tender = submission.tender
    is_bidder = identity_services.can(
        user.pk, submission.bidder_context_type, submission.bidder_context_id, CAP_MANAGE,
    )
    if is_bidder and not (_belongs_to_publisher(user.pk, tender) and is_sealed(tender)):
        return submission, (submission.bidder_context_type, submission.bidder_context_id)
    try:
        _authorize(user, tender.organization_id, CAP_MANAGE)
    except ContextDenied:
        raise submission_not_found()
    _ensure_unsealed(tender, tender.submissions.count())
    open_submissions(tender.pk, actor=user)
    return submission, (CONTEXT_ORGANIZATION, tender.organization_id)


def download_document(user, submission_id):
    """`(soumission, octets du PDF déchiffré)`. `TENDER_SUBMISSION_DOWNLOADED` n'est écrit qu'après un déchiffrement
    réussi (un échec laisse `TENDER_DECRYPT_FAILED_DOCUMENT`)."""
    submission, context = _authorize_download(user, submission_id)
    content = open_document(submission, actor=user)
    record_audit(user, 'TENDER_SUBMISSION_DOWNLOADED', target=submission, context=context)
    return submission, content


# --- Purge (événement `identity.seller_context_removed`) ----------------------------------------------------

def purge_context(context_type, context_id) -> int:
    """Compte ou prestataire supprimé : les soumissions non ouvertes du prestataire sont effacées, les ouvertes
    sont conservées (pièces d'une attribution) ; la référence au compte déposant est retirée. Idempotent."""
    parsed = parse_uuid(context_id)
    if parsed is None:
        return 0
    with transaction.atomic():
        if context_type == 'USER':
            return TenderSubmission.objects.filter(submitted_by_id=parsed).update(submitted_by_id=None)
        if context_type == CONTEXT_PROVIDER:
            deleted, _ = TenderSubmission.objects.filter(
                bidder_context_type=CONTEXT_PROVIDER, bidder_context_id=parsed, tender__opened_at__isnull=True,
            ).delete()
            return deleted
    return 0


# --- Démonstration --------------------------------------------------------------------------------------------

def find_tender_id(organization_id, reference):
    return Tender.objects.filter(
        organization_id=organization_id, reference=reference.upper(),
    ).values_list('pk', flat=True).first()


def has_submission(tender_id, context_type, context_id) -> bool:
    return TenderSubmission.objects.filter(
        tender_id=tender_id, bidder_context_type=context_type, bidder_context_id=context_id,
    ).exists()
