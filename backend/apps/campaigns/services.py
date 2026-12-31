"""Interface publique du domaine `campaigns` : campagnes de financement des ONG et dons (CDC §3.12).

Règles tenues ici :
- un don n'est `CONFIRMED` que par l'événement `payments.payment_succeeded` (webhook signé ou interrogation
  authentifiée du fournisseur), jamais par la réponse de l'interface (règle 7) ; le montant du don est relu contre le
  paiement (montant discordant : aucun effet) ;
- états indépendants (règle 8) : campagne, don, paiement et remboursement ne se réécrivent jamais mutuellement ;
- aucune commission (règle 6) ni portefeuille (règle 9) : le fournisseur reverse directement à l'organisation ;
- données personnelles par finalité (règle 10) : aucune liste publique de donateurs ; un don anonyme n'expose jamais
  son auteur, même à l'organisation ; seul un nom d'affichage public (prénom et initiale) est donné pour un don non
  anonyme, au propriétaire et à l'administrateur ;
- toute action sensible est journalisée (règle 12) ;
- autres domaines : uniquement leurs `services.py` ; écritures sous le verrou de la ligne de la campagne.
"""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Count, Sum
from django.utils import timezone
from rest_framework.exceptions import NotFound

from apps.catalog import services as catalog_services
from apps.common.contexts import CONTEXT_ORGANIZATION, CONTEXT_USER, DENY_RELATION, ContextDenied
from apps.common.exception_handler import CodedAPIException
from apps.common.image_uploads import delete_image_after_commit
from apps.common.locking import lock_row
from apps.common.presentation import public_organization_ids
from apps.common.promotion_targets import PromotionTargetInfo
from apps.common.utils import parse_uuid
from apps.identity import services as identity_services
from apps.moderation.services import record_audit
from apps.payments import services as payment_services
from apps.platform_core.registry import PermanentEventError
from apps.platform_core.services import publish_event

from .models import Campaign, CampaignsSettings, Donation

PURPOSE_DONATION = 'donation'
NGO_TYPE = 'ONG'
CAP_VIEW = 'campaign.view_internal'
CAP_CREATE = 'campaign.publish'  # créer et publier : engage l'organisation
CAP_EDIT = 'campaign.edit'
CAP_WITHDRAW = 'campaign.withdraw'  # clôturer, mettre les dons en pause, retirer la photo
CAP_VIEW_DONORS = 'campaign.view_donors'
ORPHAN_DONATION_MINUTES = 30
PENDING_WINDOW_MINUTES = 60
STAFF_PERMISSION = 'campaigns.change_campaign'
CLOSED_BY_STAFF = 'closed_by_staff'  # `status_reason` d'une clôture décidée par le personnel
EDITABLE_AFTER_PUBLICATION = ('description', 'funds_use', 'image', 'donations_enabled', 'ends_at')


def get_settings() -> CampaignsSettings:
    return CampaignsSettings.get_solo()


def _error(detail, code, status=409, **extra):
    return CodedAPIException(detail, code, status, extra=extra or None)


def _field_error(field, message):
    return CodedAPIException({field: [message]}, 'invalid', 400)


# --- Montants et réglages -------------------------------------------------------------------------------------

def amount_limits(currency, config=None):
    config = config or get_settings()
    if currency == 'CDF':
        return config.min_donation_cdf, config.max_donation_cdf
    return config.min_donation_usd, config.max_donation_usd


def suggested_amounts(currency, config=None):
    config = config or get_settings()
    raw = config.suggested_cdf if currency == 'CDF' else config.suggested_usd
    values = []
    for item in raw if isinstance(raw, list) else []:
        try:
            values.append(str(Decimal(str(item)).quantize(Decimal('0.01'))))
        except (InvalidOperation, ValueError):
            continue
    return values


def closed_reason(campaign, config=None, now=None):
    """Code de la raison pour laquelle les dons sont fermés, ou `None` si la campagne en accepte."""
    config, now = config or get_settings(), now or timezone.now()
    if not config.donations_enabled:
        return 'donations_disabled'
    if campaign.status != Campaign.ACTIVE:
        return 'campaign_not_active'
    if campaign.starts_at and campaign.starts_at > now:
        return 'not_started'
    if campaign.ends_at <= now:
        return 'ended'
    if not campaign.donations_enabled:
        return 'campaign_paused'
    return None


def totals_by_campaign(campaign_ids) -> dict:
    """`{campagne: (total confirmé, nombre de dons confirmés)}` : seuls les dons `CONFIRMED` comptent."""
    ids = list(campaign_ids)
    rows = (Donation.objects.filter(campaign_id__in=ids, status=Donation.CONFIRMED)
            .values_list('campaign_id').annotate(total=Sum('amount'), n=Count('id')).order_by())
    found = {campaign_id: (Decimal(total or 0).quantize(Decimal('0.01')), n) for campaign_id, total, n in rows}
    return {campaign_id: found.get(campaign_id, (Decimal('0.00'), 0)) for campaign_id in ids}


def counts_for_management(campaign_ids) -> dict:
    ids = list(campaign_ids)
    pending = dict(Donation.objects.filter(campaign_id__in=ids, status=Donation.PENDING_PAYMENT)
                   .values_list('campaign_id').annotate(n=Count('id')).order_by())
    anonymous = dict(Donation.objects.filter(campaign_id__in=ids, status=Donation.CONFIRMED, is_anonymous=True)
                     .values_list('campaign_id').annotate(n=Count('id')).order_by())
    return {c: {'pending': pending.get(c, 0), 'anonymous': anonymous.get(c, 0)} for c in ids}


# --- Lecture publique -----------------------------------------------------------------------------------------

def public_queryset():
    """Campagnes actives ou closes d'organisations publiques (brouillons et suspendues jamais publics)."""
    queryset = Campaign.objects.filter(status__in=(Campaign.ACTIVE, Campaign.CLOSED))
    # Sous-requête côté base : aucune liste d'identifiants relue à chaque appel (PERF-1).
    return queryset.filter(organization_id__in=identity_services.public_organization_ids_queryset())


def get_public_campaign(campaign_id) -> Campaign:
    campaign = Campaign.objects.filter(pk=campaign_id, status__in=(Campaign.ACTIVE, Campaign.CLOSED)).first()
    if campaign is None or not identity_services.is_seller_context_public(CONTEXT_ORGANIZATION, campaign.organization_id):
        raise NotFound("Campagne introuvable.")
    return campaign


def get_promotion_targets(ids) -> dict:
    """`{id: PromotionTargetInfo}` des campagnes désignées, pour les promotions (ECA-08-S5). Lecture seule, nombre de
    requêtes constant ; un identifiant inconnu est absent. Promouvable : la campagne accepte des dons maintenant
    (`closed_reason`) et son organisation est publique. Terminée sans retour : clôturée ou date de fin passée (une
    suspension ou des dons en pause se lèvent). Ni ville, ni commune, ni catégorie : une campagne n'en a pas.

    « ONG vérifiée » (ECA-01) n'existe pas encore : la vente reste coupée côté `payments`
    (`campaign_promotions_enabled`) ; la vérification devra être exigée ici avant de l'ouvrir."""
    campaigns = list(Campaign.objects.filter(pk__in=list(ids)))
    if not campaigns:
        return {}
    config, now = get_settings(), timezone.now()
    public = public_organization_ids({campaign.organization_id for campaign in campaigns})
    return {
        campaign.pk: PromotionTargetInfo(
            id=campaign.pk, owner_context_type=CONTEXT_ORGANIZATION, owner_context_id=campaign.organization_id,
            title=campaign.title, image_url=campaign.image.url if campaign.image else None, city_id=None,
            commune_id=None, category_id=None, date=campaign.ends_at,
            is_promotable=closed_reason(campaign, config, now) is None and campaign.organization_id in public,
            is_ended=campaign.status == Campaign.CLOSED or campaign.ends_at <= now,
        )
        for campaign in campaigns
    }


# --- ONG ----------------------------------------------------------------------------------------------------------------

def ensure_organization_context(ctx):
    if ctx.type != CONTEXT_ORGANIZATION:
        raise _error("Choisissez l'organisation (ONG) pour gérer des campagnes.", 'organizer_context_required', 403)
    return ctx


def ensure_ngo(organization_id):
    summary = identity_services.get_seller_summaries([(CONTEXT_ORGANIZATION, organization_id)]).get(
        (CONTEXT_ORGANIZATION, organization_id))
    if summary is None or summary.org_type != NGO_TYPE:
        raise _error("Seule une organisation de type ONG peut lancer une campagne.", 'ngo_required', 403)


def get_managed_campaign(user, campaign_id, capability, *alternatives):
    """`(campagne, contexte)` d'après l'organisation DÉTENTRICE de la campagne (jamais l'en-tête). 404 pour un tiers.
    Une des capacités citées suffit ; sinon le refus de la première."""
    campaign = Campaign.objects.filter(pk=campaign_id).first()
    if campaign is None:
        raise NotFound("Campagne introuvable.")
    denials = []
    for candidate in (capability, *alternatives):
        try:
            return campaign, identity_services.authorize_on(
                user, CONTEXT_ORGANIZATION, campaign.organization_id, candidate)
        except ContextDenied as exc:
            denials.append(exc)
    if denials[0].get_codes() == DENY_RELATION:
        raise NotFound("Campagne introuvable.")
    raise denials[0]


def _locked_managed_campaign(user, campaign_id, capability, *alternatives):
    """Dans une transaction : verrou de la campagne puis autorisation refaite (écriture sensible)."""
    if not Campaign.objects.filter(pk=campaign_id).exists():
        raise NotFound("Campagne introuvable.")
    lock_row(Campaign, campaign_id)
    return get_managed_campaign(user, campaign_id, capability, *alternatives)


def _audit(actor, action, campaign, details=''):
    record_audit(actor, action, target=campaign, details=details,
                 context=(CONTEXT_ORGANIZATION, campaign.organization_id))


def _check_content(data, campaign=None):
    def value(name):
        return data[name] if name in data else getattr(campaign, name, None)

    if 'goal_amount' in data and data['goal_amount'] <= 0:
        raise _field_error('goal_amount', "L'objectif doit être positif.")
    if 'ends_at' in data and data['ends_at'] <= timezone.now():
        raise _field_error('ends_at', "La date de fin doit être dans le futur.")
    starts_at, ends_at = value('starts_at'), value('ends_at')
    if starts_at and ends_at and ends_at <= starts_at:
        raise _field_error('ends_at', "La fin doit suivre le début.")
    text = ' '.join(str(value(name) or '') for name in ('title', 'description', 'funds_use'))
    if catalog_services.find_forbidden_keywords(text):
        raise _field_error('title', "Le contenu contient un terme interdit.")


def create_campaign(user, ctx, data) -> Campaign:
    ensure_organization_context(ctx)
    identity_services.authorize_on(user, ctx.type, ctx.id, CAP_CREATE)
    ensure_ngo(ctx.id)
    _check_content(data)
    with transaction.atomic():
        campaign = Campaign(organization_id=ctx.id, created_by_id=user.pk, **data)
        campaign.save()
        identity_services.authorize_on(user, ctx.type, ctx.id, CAP_CREATE)  # refaite sous transaction
        _audit(user, 'CAMPAIGN_CREATED', campaign, f'goal={campaign.goal_amount} {campaign.currency}')
    return campaign


def _is_withdrawal(data) -> bool:
    """Modification qui ne fait que réduire l'exposition : dons mis en pause, photo retirée, et rien d'autre."""
    return (bool(data) and set(data) <= {'donations_enabled', 'image'}
            and data.get('donations_enabled', False) is False and data.get('image') is None)


def update_campaign(user, campaign_id, data) -> Campaign:
    with transaction.atomic():
        campaign, _ = _locked_managed_campaign(user, campaign_id, CAP_EDIT, CAP_WITHDRAW)
        identity_services.authorize_on(  # le droit du geste, avant toute règle métier
            user, CONTEXT_ORGANIZATION, campaign.organization_id, CAP_WITHDRAW if _is_withdrawal(data) else CAP_EDIT)
        photo_removal = data == {'image': None}  # réduit l'exposition : permis aussi après la clôture
        # Campagne arrêtée par le personnel : sa photo peut être la preuve du motif, l'ONG ne l'efface plus.
        stopped_by_staff = campaign.status == Campaign.SUSPENDED or campaign.status_reason == CLOSED_BY_STAFF
        if stopped_by_staff or (campaign.status == Campaign.CLOSED and not photo_removal):
            raise _error("Cette campagne ne peut plus être modifiée.", 'campaign_not_editable')
        if campaign.status == Campaign.ACTIVE:
            for name in data:
                if name not in EDITABLE_AFTER_PUBLICATION:
                    raise _field_error(name, "Ce champ ne change plus après la publication.")
            if 'ends_at' in data and data['ends_at'] < campaign.ends_at:
                raise _field_error('ends_at', "Après publication, la date de fin ne peut que être prolongée.")
        if not photo_removal:
            _check_content(data, campaign)
        changed = {k: v for k, v in data.items() if k == 'image' or getattr(campaign, k) != v}
        if changed:
            old_image = campaign.image
            for name, value in changed.items():
                setattr(campaign, name, value)
            campaign.save()
            if 'image' in changed:
                delete_image_after_commit(old_image, f"la campagne {campaign.pk}")
            _audit(user, 'CAMPAIGN_UPDATED', campaign, 'fields=' + ','.join(sorted(changed)))
    return campaign


def publish(user, campaign_id) -> Campaign:
    with transaction.atomic():
        campaign, _ = _locked_managed_campaign(user, campaign_id, CAP_CREATE)
        if campaign.status != Campaign.DRAFT or campaign.ends_at <= timezone.now():
            raise _error("Seul un brouillon dont la fin est à venir peut être publié.", 'campaign_not_publishable')
        ensure_ngo(campaign.organization_id)
        if not identity_services.is_seller_context_public(CONTEXT_ORGANIZATION, campaign.organization_id):
            raise _error("L'organisation n'est pas publique : la campagne ne peut pas être publiée.",
                         'organization_not_public')
        campaign.status, campaign.published_at = Campaign.ACTIVE, timezone.now()
        campaign.save(update_fields=['status', 'published_at', 'updated_at'])
        _audit(user, 'CAMPAIGN_PUBLISHED', campaign)
        publish_event('campaigns.campaign_published', aggregate_type='campaign', aggregate_id=campaign.id, payload={
            'campaign_id': str(campaign.id), 'organization_id': str(campaign.organization_id)})
    return campaign


def _close_locked(campaign, reason, actor=None, action='CAMPAIGN_CLOSED'):
    now = timezone.now()
    campaign.status, campaign.status_reason, campaign.closed_at = Campaign.CLOSED, reason, now
    campaign.save(update_fields=['status', 'status_reason', 'closed_at', 'updated_at'])
    _audit(actor, action, campaign, f'reason={reason}')
    _publish_closed(campaign, now)


def _publish_closed(campaign, now):
    """Fin définitive d'une campagne. Une échéance peut être traitée en retard : la fin date alors de `ends_at`."""
    publish_event('campaigns.campaign_closed', aggregate_type='campaign', aggregate_id=campaign.id, payload={
        'campaign_id': str(campaign.id), 'ended_at': min(now, campaign.ends_at).isoformat()})


def close(user, campaign_id) -> Campaign:
    """Clôture par l'ONG. Les dons en cours de paiement restent confirmables (l'argent peut déjà être parti)."""
    with transaction.atomic():
        campaign, _ = _locked_managed_campaign(user, campaign_id, CAP_WITHDRAW)
        if campaign.status != Campaign.ACTIVE:
            raise _error("Seule une campagne active peut être clôturée.", 'campaign_not_closable')
        _close_locked(campaign, 'closed_by_organization', user)
    return campaign


# --- Personnel (journalisé) ---------------------------------------------------------------------------------------

def ensure_staff(actor):
    if actor is None or not actor.is_active or not actor.has_perm(STAFF_PERMISSION):
        raise CodedAPIException("Action réservée au personnel.", 'DENY_PERMISSION', 403)


def _staff_campaign(campaign_id):
    campaign_id = parse_uuid(campaign_id)
    if campaign_id is None or not Campaign.objects.filter(pk=campaign_id).exists():
        raise NotFound("Campagne introuvable.")
    lock_row(Campaign, campaign_id)
    return Campaign.objects.get(pk=campaign_id)


def staff_suspend(campaign_id, actor, reason_code) -> Campaign:
    ensure_staff(actor)
    reason_code = (reason_code or 'staff')[:30]
    with transaction.atomic():
        campaign = _staff_campaign(campaign_id)
        if campaign.status != Campaign.ACTIVE:
            raise _error("Seule une campagne active peut être suspendue.", 'campaign_not_suspendable')
        campaign.status, campaign.status_reason, campaign.suspended_at = Campaign.SUSPENDED, reason_code, timezone.now()
        campaign.save(update_fields=['status', 'status_reason', 'suspended_at', 'updated_at'])
        _audit(actor, 'CAMPAIGN_SUSPENDED', campaign, f'reason={reason_code}')
    return campaign


def staff_reinstate(campaign_id, actor) -> Campaign:
    ensure_staff(actor)
    with transaction.atomic():
        campaign = _staff_campaign(campaign_id)
        if campaign.status != Campaign.SUSPENDED or campaign.ends_at <= timezone.now():
            raise _error("Cette campagne ne peut pas être reprise.", 'campaign_not_reinstatable')
        campaign.status, campaign.status_reason, campaign.suspended_at = Campaign.ACTIVE, '', None
        campaign.save(update_fields=['status', 'status_reason', 'suspended_at', 'updated_at'])
        _audit(actor, 'CAMPAIGN_REINSTATED', campaign)
    return campaign


def staff_close(campaign_id, actor) -> Campaign:
    ensure_staff(actor)
    with transaction.atomic():
        campaign = _staff_campaign(campaign_id)
        if campaign.status not in (Campaign.ACTIVE, Campaign.SUSPENDED):
            raise _error("Cette campagne ne peut pas être clôturée.", 'campaign_not_closable')
        _close_locked(campaign, CLOSED_BY_STAFF, actor)
    return campaign


def staff_queryset(status=None):
    queryset = Campaign.objects.all()
    return queryset.filter(status=status) if status else queryset


# --- Don ---------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class DonationResult:
    donation: Donation
    created: bool


def _replay(existing, user, campaign_id, amount, anonymous, message, method, msisdn) -> DonationResult:
    """Même clé : mêmes paramètres exigés ; retransmet au besoin, sans jamais créer un second paiement."""
    if ((existing.campaign_id, existing.amount, existing.is_anonymous, existing.message)
            != (campaign_id, amount, anonymous, message)):
        raise payment_services.IdempotencyConflict()
    if (existing.status == Donation.PENDING_PAYMENT and method
            and (existing.payment_id is None or payment_services.needs_submission(existing.payment_id))):
        _pay(existing, existing.campaign, user, method, msisdn)
    existing.refresh_from_db()
    return DonationResult(existing, False)


def _check_amount(amount, currency, campaign_currency, config):
    if currency is not None and currency != campaign_currency:
        raise _error("La devise du don doit être celle de la campagne.", 'currency_mismatch', 400)
    minimum, maximum = amount_limits(campaign_currency, config)
    if amount < minimum:
        raise _error(f"Le don minimum est de {minimum} {campaign_currency}.", 'amount_below_minimum', 400,
                     minimum=str(minimum))
    if amount > maximum:
        raise _error(f"Le don maximum est de {maximum} {campaign_currency}.", 'amount_above_maximum', 400,
                     maximum=str(maximum))


def create_donation(*, user, campaign_id, amount, currency=None, anonymous=False, message='', idempotency_key,
                    method, msisdn='') -> DonationResult:
    """Don à titre personnel. Le montant libre est borné par les réglages ; la devise est celle de la campagne. Places
    et paiement : le paiement est créé hors transaction, le don n'est confirmé qu'à la seule notification signée."""
    identity_services.authorize_on(user, CONTEXT_USER, user.pk, CAP_VIEW)  # garde de l'état du compte
    amount = Decimal(amount).quantize(Decimal('0.01'))
    message = (message or '').strip()
    existing = Donation.objects.filter(donor_id=user.pk, idempotency_key=idempotency_key).select_related('campaign').first()
    if existing is not None:
        return _replay(existing, user, campaign_id, amount, anonymous, message, method, msisdn)

    config = get_settings()
    if not config.donations_enabled:
        raise _error("Les dons sont momentanément indisponibles.", 'donations_disabled', 503)
    campaign = get_public_campaign(campaign_id)
    # Avant toute écriture : interrupteurs, fournisseur et reversement direct (règle 9).
    payment_services.precheck_payment(purpose_type=PURPOSE_DONATION, currency=campaign.currency, method=method)
    _check_amount(amount, currency, campaign.currency, config)

    with transaction.atomic():
        lock_row(Campaign, campaign.pk)
        existing = Donation.objects.filter(donor_id=user.pk, idempotency_key=idempotency_key).first()
        if existing is None:
            donation = _reserve(user, campaign.pk, amount, anonymous, message, idempotency_key, config)
    if existing is not None:
        return _replay(existing, user, campaign_id, amount, anonymous, message, method, msisdn)
    _pay(donation, donation.campaign, user, method, msisdn)
    donation.refresh_from_db()
    return DonationResult(donation, True)


def _reserve(user, campaign_id, amount, anonymous, message, idempotency_key, config) -> Donation:
    """Sous le verrou de la campagne : état relu puis écrit."""
    now = timezone.now()
    campaign = Campaign.objects.get(pk=campaign_id)
    reason = closed_reason(campaign, config, now)
    if reason in ('campaign_not_active', 'not_started', 'ended'):
        raise _error("Cette campagne n'accepte plus de dons.", 'campaign_not_open')
    if reason == 'campaign_paused':
        raise _error("Les dons de cette campagne sont suspendus par l'organisation.", 'donations_paused')
    if Donation.objects.filter(
            campaign=campaign, donor_id=user.pk, status=Donation.PENDING_PAYMENT,
            created_at__gt=now - timedelta(minutes=PENDING_WINDOW_MINUTES),
    ).count() >= config.max_pending_donations:
        raise _error("Terminez vos dons en attente avant d'en faire un autre.", 'too_many_pending_donations')
    return Donation.objects.create(
        campaign=campaign, donor_id=user.pk, amount=amount, currency=campaign.currency, is_anonymous=bool(anonymous),
        message=message, idempotency_key=idempotency_key,
    )


def _pay(donation, campaign, user, method, msisdn):
    result = payment_services.create_payment(
        idempotency_key=f'donation:{donation.id}', payer_user_id=user.pk, payer_context_type=CONTEXT_USER,
        payer_context_id=user.pk, purpose_type=PURPOSE_DONATION, purpose_id=donation.id, item_amount=donation.amount,
        currency=donation.currency, method=method, msisdn=msisdn,
        # Reversement DIRECT à l'organisation par le fournisseur : la plateforme ne détient jamais les fonds.
        beneficiary_type=CONTEXT_ORGANIZATION, beneficiary_id=campaign.organization_id,
    )
    Donation.objects.filter(pk=donation.pk, payment_id__isnull=True).update(
        payment_id=result.payment_id, updated_at=timezone.now())


# --- Abonnés aux événements de paiement (idempotents, filtrent `purpose_type`) ------------------------------------

def _load_donation(payload):
    donation_id = parse_uuid(payload.get('purpose_id'))
    donation = Donation.objects.filter(pk=donation_id).first() if donation_id else None
    if donation is None:
        raise PermanentEventError("don inconnu")
    return donation


def on_payment_succeeded(payload):
    if payload.get('purpose_type') != PURPOSE_DONATION:
        return
    donation = _load_donation(payload)
    payment = payment_services.get_payment(parse_uuid(payload.get('payment_id')))
    if (payment is None or payment.purpose_id != donation.id or payment.item_amount != donation.amount
            or payment.currency != donation.currency
            or Decimal(str(payload.get('total_amount'))) != payment.total_amount):
        # Paiement réussi, don non confirmé (montant discordant) : cas + remboursement à approuver. On ne lève pas :
        # l'exception annulerait ces écritures avec la transaction de l'abonné.
        return payment_services.flag_unserved(payment)
    with transaction.atomic():
        lock_row(Campaign, donation.campaign_id)
        donation = Donation.objects.select_related('campaign').get(pk=donation.pk)
        if donation.status in (Donation.CONFIRMED, Donation.REFUNDED):
            return  # rejeu : aucun second effet
        # Même une campagne close ou suspendue entre-temps : le donateur a payé, le don est confirmé.
        donation.status, donation.status_reason = Donation.CONFIRMED, ''
        donation.confirmed_at, donation.payment_id = timezone.now(), payment.id
        donation.save(update_fields=['status', 'status_reason', 'confirmed_at', 'payment_id', 'updated_at'])
        _audit(None, 'DONATION_CONFIRMED', donation.campaign, f'donation={donation.id}; amount={donation.amount} {donation.currency}')
        publish_event('campaigns.donation_confirmed', aggregate_type='donation', aggregate_id=donation.id, payload={
            'donation_id': str(donation.id), 'campaign_id': str(donation.campaign_id),
        })


def on_payment_closed(payload):
    """Paiement échoué, expiré ou annulé : le don en attente est annulé."""
    if payload.get('purpose_type') != PURPOSE_DONATION:
        return
    donation = _load_donation(payload)
    with transaction.atomic():
        lock_row(Campaign, donation.campaign_id)
        Donation.objects.filter(pk=donation.pk, status=Donation.PENDING_PAYMENT).update(
            status=Donation.CANCELLED, status_reason='payment_closed', updated_at=timezone.now())


def on_refund_changed(payload):
    """Remboursement TOTAL confirmé : le don ne compte plus dans le total collecté."""
    if (payload.get('purpose_type') != PURPOSE_DONATION or payload.get('refund_status') != 'REFUNDED'
            or not payload.get('is_full')):
        return
    donation = _load_donation(payload)
    with transaction.atomic():
        lock_row(Campaign, donation.campaign_id)
        changed = Donation.objects.filter(pk=donation.pk, status=Donation.CONFIRMED).update(
            status=Donation.REFUNDED, status_reason='refunded', updated_at=timezone.now())
        if changed:
            _audit(None, 'DONATION_REFUNDED', donation.campaign, f'donation={donation.id}')


def close_ended(now=None) -> dict:
    """Commande cron : clôt les campagnes échues ; signale la fin d'une campagne suspendue échue ; rattache ou annule
    les dons restés sans paiement (coupure)."""
    now = now or timezone.now()
    counts = {'closed': 0, 'cancelled_donations': 0}
    for campaign_id in list(Campaign.objects.filter(status=Campaign.ACTIVE, ends_at__lte=now).values_list('pk', flat=True)):
        with transaction.atomic():
            lock_row(Campaign, campaign_id)
            campaign = Campaign.objects.get(pk=campaign_id)
            if campaign.status == Campaign.ACTIVE and campaign.ends_at <= now:
                _close_locked(campaign, 'ended')
                counts['closed'] += 1
    # Suspendue et échue : statut et motif du personnel restent (ils protègent la photo, et la campagne ne redevient pas
    # publique) ; `closed_at` marque que la fin a été signalée, une seule fois.
    ended = Campaign.objects.filter(status=Campaign.SUSPENDED, ends_at__lte=now, closed_at__isnull=True)
    for campaign_id in list(ended.values_list('pk', flat=True)):
        with transaction.atomic():
            lock_row(Campaign, campaign_id)
            campaign = Campaign.objects.get(pk=campaign_id)
            if campaign.status == Campaign.SUSPENDED and campaign.ends_at <= now and campaign.closed_at is None:
                campaign.closed_at = now
                campaign.save(update_fields=['closed_at', 'updated_at'])
                _audit(None, 'CAMPAIGN_ENDED_WHILE_SUSPENDED', campaign)
                _publish_closed(campaign, now)
    cutoff = now - timedelta(minutes=ORPHAN_DONATION_MINUTES)
    for donation in Donation.objects.filter(status=Donation.PENDING_PAYMENT, payment_id__isnull=True, created_at__lte=cutoff):
        payment = payment_services.find_payment_for_purpose(PURPOSE_DONATION, donation.id)
        if payment is not None:
            Donation.objects.filter(pk=donation.pk, payment_id__isnull=True).update(payment_id=payment.id)
            continue
        with transaction.atomic():
            lock_row(Campaign, donation.campaign_id)
            counts['cancelled_donations'] += Donation.objects.filter(
                pk=donation.pk, status=Donation.PENDING_PAYMENT, payment_id__isnull=True,
            ).update(status=Donation.CANCELLED, status_reason='no_payment', updated_at=now)
    return counts


# --- Lectures ----------------------------------------------------------------------------------------------------------

def donations_of(user_id):
    return Donation.objects.filter(donor_id=user_id).select_related('campaign').order_by('-created_at', 'id')


def donations_of_campaign(campaign_id, status=Donation.CONFIRMED):
    return Donation.objects.filter(campaign_id=campaign_id, status=status).order_by('-confirmed_at', '-created_at', 'id')


def find_campaign(organization_id, title):
    """Retrouve une campagne par organisation et titre (données de démonstration idempotentes)."""
    return Campaign.objects.filter(organization_id=organization_id, title=title).first()


def managed_queryset(organization_id, status=None):
    queryset = Campaign.objects.filter(organization_id=organization_id)
    return queryset.filter(status=status) if status else queryset


# --- Registre d'obligations de fermeture d'organisation (ADR 0011 §6.4) -------------------------------------------

def open_closure_obligations(context_type, context_id) -> list:
    """Codes seulement, lecture seule : `campaigns_running` tant qu'une campagne de l'organisation est active ou
    suspendue (des fonds sont engagés)."""
    if context_type != CONTEXT_ORGANIZATION:
        return []
    running = Campaign.objects.filter(
        organization_id=context_id, status__in=(Campaign.ACTIVE, Campaign.SUSPENDED))
    return ['campaigns_running'] if running.exists() else []


# --- Accueil public agrégé (PERF-1b) -------------------------------------------------------------------------

def public_home_campaigns(request, limit: int) -> list:
    """Campagnes actives (même filtre et même tri que `GET campaigns/?status=active`), cartes par lot."""
    from .serializers import CampaignPresenter

    campaigns = list(public_queryset().filter(status=Campaign.ACTIVE).order_by('ends_at', 'id')[:limit])
    presenter = CampaignPresenter(request, campaigns)
    return [presenter.card(c) for c in campaigns]
