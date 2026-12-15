"""Promotions « Sponsorisé » (L1-13) : achat, activation sur paiement confirmé, expiration, suspension, emplacements.

Règle 5 : une promotion n'entre jamais dans le classement organique ; les emplacements sponsorisés forment une liste
SÉPARÉE, libellée « Sponsorisé », intercalée au plus 1 sur N (5 par défaut, réglage) sans jamais réordonner les
résultats organiques. Règle 7 : ACTIVE seulement après `payments.payment_succeeded`. Règle 8 : l'état de la promotion
est indépendant de celui du paiement et du remboursement. Règle 11 : formules, durées et prix sont en base.

POINT D'INTÉGRATION POUR `marketplace` (aucune modification des vues ici) :

    sponsored = promotions_services.sponsored_slots(city_id=..., category_id=..., limit=page_size,
                                                    exclude_ids=ids_organiques_de_la_page)
    items = promotions_services.merge_sponsored(organic_items, sponsored)   # organiques inchangés et dans l'ordre
"""
import random
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound

from apps.catalog import services as catalog_services
from apps.common.contexts import CONTEXT_ORGANIZATION
from apps.common.exception_handler import CodedAPIException
from apps.common.locking import lock_row
from apps.common.utils import parse_uuid
from apps.identity import services as identity_services
from apps.marketplace import services as marketplace_services
from apps.moderation.services import record_audit
from apps.platform_core.registry import PermanentEventError

from . import conf, plans_services, services as payment_services, states
from .models import HolderLock, Promotion, PromotionPackage, PromotionsSettings

SPONSORED_LABEL = 'Sponsorisé'
TARGET_TYPES = (Promotion.TARGET_OFFER, Promotion.TARGET_ORGANIZATION)


def get_settings() -> PromotionsSettings:
    return PromotionsSettings.get_solo()


class PromotionsDisabled(CodedAPIException):
    def __init__(self):
        super().__init__("Les promotions sont momentanément indisponibles.", 'payments_disabled', 503)


# --- Catalogue ------------------------------------------------------------------------------------------------------

def is_package_purchasable(package, currency) -> bool:
    if not package.is_active or (package.is_demo and conf.environment() == 'production'):
        return False
    return package.prices.filter(currency=currency).exists()


def serialize_package(package):
    prices = list(package.prices.order_by('currency'))
    return {
        'code': package.code, 'name': package.name, 'description': package.description,
        'duration_days': package.duration_days, 'is_demo': package.is_demo,
        'prices': [{'currency': p.currency, 'amount': str(p.amount)} for p in prices],
        'purchasable_currencies': [p.currency for p in prices if is_package_purchasable(package, p.currency)],
    }


def list_packages():
    packages = PromotionPackage.objects.filter(is_active=True).order_by('sort_order', 'code')
    if conf.environment() == 'production':
        packages = packages.exclude(is_demo=True)
    return [serialize_package(p) for p in packages]


# --- Achat ------------------------------------------------------------------------------------------------------------

def _resolve_target(user, ctx, target_type, target_id):
    """La cible appartient au contexte actif et peut être promue. 404 sinon (aucun oracle d'existence)."""
    if target_type == Promotion.TARGET_OFFER:
        offer = marketplace_services.get_offer(target_id)
        if offer is None or (offer.seller_context_type, offer.seller_context_id) != (ctx.type, ctx.id):
            raise NotFound("Cible introuvable.")
        identity_services.authorize_on(user, ctx.type, ctx.id, 'offer.edit')
        if not (offer.is_available and offer.seller_is_public) or offer.is_hidden_by_moderation:
            raise CodedAPIException("Cette offre n'est pas publique : elle ne peut pas être promue.",
                                    'target_not_promotable', 409)
        return
    if target_type == Promotion.TARGET_ORGANIZATION:
        if ctx.type != CONTEXT_ORGANIZATION or ctx.id != target_id:
            raise NotFound("Cible introuvable.")
        identity_services.authorize_on(user, ctx.type, ctx.id, 'org.edit_profile')
        if not identity_services.is_seller_context_public(ctx.type, ctx.id):
            raise CodedAPIException("Cette organisation n'est pas publique : elle ne peut pas être promue.",
                                    'target_not_promotable', 409)
        return
    raise CodedAPIException({'target_type': ["Type de cible inconnu."]}, 'invalid', 400)


def create_promotion(*, user, ctx, target_type, target_id, package_code, currency, city_id, category_id, method,
                     msisdn, idempotency_key):
    """Achète une promotion. Renvoie `(promotion, created)`. Le prix vient de la base ; la promotion reste
    PENDING_PAYMENT jusqu'à la confirmation signée du fournisseur."""
    plans_services.ensure_billing(ctx, 'purchase')
    wanted = (target_type, target_id, package_code, currency, city_id, category_id, ctx.type, ctx.id)

    def replay(existing):
        if (existing.target_type, existing.target_id, existing.package_code, existing.currency, existing.city_id,
                existing.category_id, existing.owner_context_type, existing.owner_context_id) != wanted:
            raise payment_services.IdempotencyConflict()
        if existing.status == Promotion.PENDING_PAYMENT and (
                existing.payment_id is None or payment_services.needs_submission(existing.payment_id)):
            _pay(existing, user, method, msisdn)
        existing.refresh_from_db()
        return existing, False

    existing = Promotion.objects.filter(buyer_id=user.pk, idempotency_key=idempotency_key).first()
    if existing is not None:
        return replay(existing)
    if not get_settings().promotions_enabled:
        raise PromotionsDisabled()
    package = PromotionPackage.objects.filter(code=package_code).first()
    if package is None:
        raise CodedAPIException("Formule introuvable.", 'package_not_found', 404)
    if not is_package_purchasable(package, currency):
        raise CodedAPIException("Cette formule n'est pas disponible dans cette devise.", 'package_not_purchasable', 409)
    if city_id is not None and not catalog_services.city_exists(city_id):
        raise CodedAPIException({'city_id': ["Ville inconnue."]}, 'invalid', 400)
    if category_id is not None and not catalog_services.category_exists(category_id):
        raise CodedAPIException({'category_id': ["Catégorie inconnue."]}, 'invalid', 400)
    _resolve_target(user, ctx, target_type, target_id)
    payment_services.precheck_payment(purpose_type=states.PURPOSE_PROMOTION, currency=currency, method=method)

    lock_id = plans_services.holder_lock(ctx.type, ctx.id)
    with transaction.atomic():
        lock_row(HolderLock, lock_id)
        existing = Promotion.objects.filter(buyer_id=user.pk, idempotency_key=idempotency_key).first()
        if existing is None:
            open_promotion = Promotion.objects.filter(
                target_type=target_type, target_id=target_id, city_id=city_id, category_id=category_id,
                status__in=(Promotion.PENDING_PAYMENT, Promotion.ACTIVE, Promotion.SUSPENDED)).first()
            if open_promotion is not None:
                raise CodedAPIException(
                    "Une promotion est déjà en cours pour cette cible et ce ciblage.", 'promotion_already_open', 409,
                    extra={'promotion_id': str(open_promotion.id)})
            promotion = Promotion.objects.create(
                target_type=target_type, target_id=target_id, owner_context_type=ctx.type, owner_context_id=ctx.id,
                buyer_id=user.pk, package=package, package_code=package.code, duration_days=package.duration_days,
                currency=currency, price_paid=package.prices.get(currency=currency).amount, city_id=city_id,
                category_id=category_id, idempotency_key=idempotency_key,
            )
            record_audit(user, 'PROMOTION_CREATED', target=promotion, context=ctx,
                         details=f'package={package.code}; target={target_type}')
    if existing is not None:
        return replay(existing)
    _pay(promotion, user, method, msisdn)
    promotion.refresh_from_db()
    return promotion, True


def _pay(promotion, user, method, msisdn):
    result = payment_services.create_payment(
        idempotency_key=f'promotion:{promotion.id}', payer_user_id=user.pk,
        payer_context_type=promotion.owner_context_type, payer_context_id=promotion.owner_context_id,
        purpose_type=states.PURPOSE_PROMOTION, purpose_id=promotion.id, item_amount=promotion.price_paid,
        currency=promotion.currency, method=method, msisdn=msisdn,
    )
    Promotion.objects.filter(pk=promotion.pk, payment_id__isnull=True).update(payment_id=result.payment_id)


# --- Abonnés aux événements de paiement (idempotents, filtrent `purpose_type`) ----------------------------------------

def _load(payload):
    promotion_id = parse_uuid(payload.get('purpose_id'))
    promotion = Promotion.objects.filter(pk=promotion_id).first() if promotion_id else None
    if promotion is None:
        raise PermanentEventError("promotion inconnue")
    return promotion


def _audit(action, promotion, details='', actor=None):
    record_audit(actor, action, target=promotion, details=details,
                 context=(promotion.owner_context_type, promotion.owner_context_id))


def on_payment_succeeded(payload):
    if payload.get('purpose_type') != states.PURPOSE_PROMOTION:
        return
    promotion = _load(payload)
    payment = payment_services.get_payment(parse_uuid(payload.get('payment_id')))
    if payment is None or payment.item_amount != promotion.price_paid or payment.currency != promotion.currency \
            or Decimal(str(payload.get('total_amount'))) != payment.total_amount:
        # Jamais d'activation sur un montant discordant : cas + remboursement à approuver (pas d'exception, qui
        # annulerait ces écritures avec la transaction de l'abonné).
        return payment_services.flag_unserved(payment)
    lock_id = plans_services.holder_lock(promotion.owner_context_type, promotion.owner_context_id)
    with transaction.atomic():
        lock_row(HolderLock, lock_id)
        promotion = Promotion.objects.get(pk=promotion.pk)
        reopen = promotion.status == Promotion.CANCELLED  # un paiement valide ne reste jamais sans effet
        if promotion.status != Promotion.PENDING_PAYMENT and not reopen:
            return  # événement rejoué ou promotion déjà traitée : aucun second effet
        now = timezone.now()
        Promotion.objects.filter(pk=promotion.pk, status=promotion.status).update(
            status=Promotion.ACTIVE, status_reason='', starts_at=now, ends_at=now + timedelta(days=promotion.duration_days),
            payment_id=payment.id)
        _audit('PAYMENT_LATE_CONFIRMATION_APPLIED' if reopen else 'PROMOTION_ACTIVATED', promotion,
               f'package={promotion.package_code}')


def on_payment_closed(payload):
    if payload.get('purpose_type') != states.PURPOSE_PROMOTION:
        return
    promotion = _load(payload)
    lock_id = plans_services.holder_lock(promotion.owner_context_type, promotion.owner_context_id)
    with transaction.atomic():
        lock_row(HolderLock, lock_id)
        if Promotion.objects.filter(pk=promotion.pk, status=Promotion.PENDING_PAYMENT).update(
                status=Promotion.CANCELLED, status_reason='payment_closed'):
            _audit('PROMOTION_CANCELLED', promotion, 'reason=payment_closed')


def on_refund_changed(payload):
    """Remboursement total confirmé : la promotion est suspendue. Un remboursement partiel ne l'arrête pas."""
    if payload.get('purpose_type') != states.PURPOSE_PROMOTION or payload.get('refund_status') != states.R_REFUNDED \
            or not payload.get('is_full'):
        return
    promotion = _load(payload)
    lock_id = plans_services.holder_lock(promotion.owner_context_type, promotion.owner_context_id)
    with transaction.atomic():
        lock_row(HolderLock, lock_id)
        if Promotion.objects.filter(pk=promotion.pk, status=Promotion.ACTIVE).update(
                status=Promotion.SUSPENDED, status_reason='refunded', suspended_at=timezone.now()):
            _audit('PROMOTION_SUSPENDED', promotion, 'reason=refunded')


# --- Personnel : suspension et reprise (journalisées) ----------------------------------------------------------------------

def _ensure_moderator(actor):
    if actor is None or not actor.is_active or not actor.has_perm('payments.change_promotion'):
        raise CodedAPIException("Action réservée au personnel.", 'DENY_PERMISSION', 403)


def suspend_promotion(promotion_id, actor, reason_code):
    """Suspend une promotion active (contenu non conforme, litige…). Sans effet sur le paiement ni sur le
    classement organique. Aucune donnée personnelle dans le motif : un code court."""
    _ensure_moderator(actor)
    reason_code = (reason_code or 'staff')[:30]
    promotion = Promotion.objects.filter(pk=promotion_id).first()
    if promotion is None:
        raise NotFound("Promotion introuvable.")
    lock_id = plans_services.holder_lock(promotion.owner_context_type, promotion.owner_context_id)
    with transaction.atomic():
        lock_row(HolderLock, lock_id)
        if Promotion.objects.filter(pk=promotion.pk, status=Promotion.ACTIVE).update(
                status=Promotion.SUSPENDED, status_reason=reason_code, suspended_at=timezone.now()) == 0:
            raise CodedAPIException("Seule une promotion active peut être suspendue.", 'promotion_not_suspendable', 409)
        _audit('PROMOTION_SUSPENDED', promotion, f'reason={reason_code}', actor=actor)
    promotion.refresh_from_db()
    return promotion


def reinstate_promotion(promotion_id, actor):
    _ensure_moderator(actor)
    promotion = Promotion.objects.filter(pk=promotion_id).first()
    if promotion is None:
        raise NotFound("Promotion introuvable.")
    lock_id = plans_services.holder_lock(promotion.owner_context_type, promotion.owner_context_id)
    with transaction.atomic():
        lock_row(HolderLock, lock_id)
        if Promotion.objects.filter(pk=promotion.pk, status=Promotion.SUSPENDED, ends_at__gt=timezone.now()).update(
                status=Promotion.ACTIVE, status_reason='', suspended_at=None) == 0:
            raise CodedAPIException("Cette promotion ne peut pas être reprise.", 'promotion_not_reinstatable', 409)
        _audit('PROMOTION_REINSTATED', promotion, actor=actor)
    promotion.refresh_from_db()
    return promotion


# --- Échéances (commande cron) ----------------------------------------------------------------------------------------

def expire_promotions(now=None) -> int:
    """Expire les promotions échues ; clôt aussi les demandes restées sans paiement (coupure à l'achat)."""
    now = now or timezone.now()
    cutoff = now - timedelta(minutes=plans_services.ORPHAN_PURCHASE_MINUTES)
    for promotion in Promotion.objects.filter(
            status=Promotion.PENDING_PAYMENT, payment_id__isnull=True, created_at__lte=cutoff):
        payment = payment_services.find_payment_for_purpose(states.PURPOSE_PROMOTION, promotion.id)
        if payment is not None:
            Promotion.objects.filter(pk=promotion.pk, payment_id__isnull=True).update(payment_id=payment.id)
        elif Promotion.objects.filter(pk=promotion.pk, status=Promotion.PENDING_PAYMENT, payment_id__isnull=True).update(
                status=Promotion.CANCELLED, status_reason='no_payment'):
            _audit('PROMOTION_CANCELLED', promotion, 'reason=no_payment')
    return Promotion.objects.filter(
        status__in=(Promotion.ACTIVE, Promotion.SUSPENDED), ends_at__lte=now,
    ).update(status=Promotion.EXPIRED, status_reason='period_elapsed')


# --- Lectures pour les statistiques (L1-14) : jamais de prix ni de paiement ------------------------------------------

@dataclass(frozen=True)
class PromotionStatsInfo:
    id: object
    status: str
    target_type: str
    target_id: object
    owner_context_type: str
    owner_context_id: object
    starts_at: object
    ends_at: object


def _stats_info(promotion) -> PromotionStatsInfo:
    return PromotionStatsInfo(**{name: getattr(promotion, name) for name in PromotionStatsInfo.__dataclass_fields__})


def get_promotion_for_stats(promotion_id):
    promotion = Promotion.objects.filter(pk=promotion_id).first()
    return _stats_info(promotion) if promotion else None


def list_started_promotions(owner_context_type, owner_context_id, *, target_offer_id=None) -> list:
    """Promotions déjà démarrées d'un contexte (ou de l'une de ses offres), les plus récentes d'abord."""
    queryset = Promotion.objects.filter(
        owner_context_type=owner_context_type, owner_context_id=owner_context_id, starts_at__isnull=False,
    )
    if target_offer_id is not None:
        queryset = queryset.filter(target_type=Promotion.TARGET_OFFER, target_id=target_offer_id)
    return [_stats_info(p) for p in queryset.order_by('-starts_at', 'id')]


def is_promotion_serving(promotion_id, now=None) -> bool:
    now = now or timezone.now()
    return get_settings().promotions_enabled and Promotion.objects.filter(
        pk=promotion_id, status=Promotion.ACTIVE, starts_at__lte=now, ends_at__gt=now,
    ).exists()


# --- Emplacements sponsorisés (liste séparée du classement organique) --------------------------------------------------

def _active_promotions(now, city_id, category_id):
    qs = Promotion.objects.filter(status=Promotion.ACTIVE, starts_at__lte=now, ends_at__gt=now)
    if city_id is not None:
        qs = qs.filter(city_id__isnull=True) | qs.filter(city_id=city_id)
    if category_id is not None:
        qs = qs.filter(category_id__isnull=True) | qs.filter(category_id=category_id)
    return list(qs.order_by('created_at'))


def sponsored_slots(*, city_id=None, category_id=None, limit=None, exclude_ids=(), rng=None, now=None) -> list:
    """Emplacements sponsorisés pour un contexte de résultats. Chaque entrée porte `sponsored: True` et le libellé
    « Sponsorisé » : le front ne peut pas la confondre avec un résultat organique. Une cible qui n'est plus publique
    (offre retirée, vendeur suspendu…) n'est jamais servie. Ordre aléatoire équitable entre les promotions."""
    now = now or timezone.now()
    cfg = get_settings()
    if not cfg.promotions_enabled:
        return []
    cap = min(limit, cfg.max_sponsored_per_page) if limit else cfg.max_sponsored_per_page
    promotions = _active_promotions(now, city_id, category_id)
    excluded = {str(x) for x in exclude_ids}
    offers = marketplace_services.get_offers_by_ids([p.target_id for p in promotions if p.target_type == Promotion.TARGET_OFFER])
    organizations = _public_organization_summaries(
        [p.target_id for p in promotions if p.target_type != Promotion.TARGET_OFFER])
    shuffled = list(promotions)
    (rng or random).shuffle(shuffled)
    slots, seen = [], set()
    for promotion in shuffled:
        if len(slots) >= cap:
            break
        key = (promotion.target_type, promotion.target_id)
        if key in seen or str(promotion.target_id) in excluded:
            continue
        item = _slot(promotion, offers, organizations)
        if item is None:
            continue
        seen.add(key)
        slots.append(item)
    return slots


def _public_organization_summaries(organization_ids) -> dict:
    """`{id: résumé}` des organisations publiques parmi `organization_ids`, par lot (PERF-1 : plus un profil complet
    par promotion). Même règle de visibilité que le profil public d'une organisation (annuaire, A7)."""
    keys = [(CONTEXT_ORGANIZATION, pk) for pk in set(organization_ids)]
    if not keys:
        return {}
    flags = identity_services.get_seller_context_public_flags(keys)
    public = [key for key in keys if flags.get(key)]
    summaries = identity_services.get_seller_summaries(public) if public else {}
    return {pk: summaries[(kind, pk)] for (kind, pk) in public if (kind, pk) in summaries}


def _slot(promotion, offers, organizations):
    base = {'sponsored': True, 'label': SPONSORED_LABEL, 'promotion_id': str(promotion.id),
            'target_type': promotion.target_type, 'target_id': str(promotion.target_id)}
    if promotion.target_type == Promotion.TARGET_OFFER:
        offer = offers.get(promotion.target_id)
        if offer is None or not (offer.is_available and offer.seller_is_public) or offer.is_hidden_by_moderation:
            return None
        return {**base, 'title': offer.title, 'image_url': offer.main_image_url,
                'seller': {'type': offer.seller_context_type, 'id': str(offer.seller_context_id)}}
    summary = organizations.get(promotion.target_id)
    if summary is None:
        return None
    return {**base, 'name': summary.display_name, 'image_url': summary.photo}


def merge_sponsored(organic: list, sponsored: list, every_n=None) -> list:
    """Intercale les emplacements : un seul après chaque bloc de `every_n` résultats organiques (au plus 1 sur N), jamais
    avant le premier bloc complet. Les résultats organiques gardent leur ordre et leur contenu."""
    every_n = every_n or get_settings().sponsored_every_n
    result, queue = [], list(sponsored)
    for index, item in enumerate(organic, start=1):
        result.append(item)
        if index % every_n == 0 and queue:
            result.append(queue.pop(0))
    return result
