"""Promotions « Sponsorisé » (L1-13) : achat, activation sur paiement confirmé, expiration, suspension, emplacements.

Règle 5 : une promotion n'entre jamais dans le classement organique ; les emplacements sponsorisés forment une liste
SÉPARÉE, libellée « Sponsorisé », intercalée au plus 1 sur N (5 par défaut, réglage ; en fin de liste si elle compte
moins de N résultats) sans jamais réordonner les résultats organiques. Règle 7 : ACTIVE seulement après
`payments.payment_succeeded`. Règle 8 : l'état de la promotion est indépendant de celui du paiement et du remboursement.
Règle 11 : formules, durées et prix sont en base.

POINT D'INTÉGRATION POUR `marketplace` (aucune modification des vues ici) :

    sponsored = promotions_services.sponsored_slots(city_id=..., category_id=..., limit=page_size,
                                                    exclude_ids=ids_organiques_de_la_page)
    items = promotions_services.merge_sponsored(organic_items, sponsored)   # organiques inchangés et dans l'ordre
"""
import random
import re
from contextlib import contextmanager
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
from apps.notifications import services as notifications_services
from apps.platform_core import quotas
from apps.platform_core.registry import PermanentEventError

from . import conf, plans_services, promotion_targets, services as payment_services, states
from .models import (
    Entitlement, HolderLock, Promotion, PromotionCreditUse, PromotionPackage, PromotionsSettings,
)

SPONSORED_LABEL = 'Sponsorisé'
# Motif (`status_reason`) d'une promotion suspendue parce que le plan qui a fourni un de ses crédits a été remboursé en
# totalité (ECA-03-R1). Elle ne peut plus être reprise et ne bloque plus sa cible.
REASON_PLAN_REFUNDED = 'plan_refunded'
# Même cas pour une promotion DÉJÀ suspendue par le personnel : non reprenable, mais elle bloque toujours sa cible
# (sinon un rachat contournerait la sanction).
REASON_PLAN_REFUNDED_HELD = 'plan_refunded_held'
# Paiement confirmé pour une cible déjà occupée par une autre promotion : jamais activée (remboursement à approuver)
REASON_TARGET_TAKEN = 'target_already_promoted'
PLAN_REFUND_REASONS = (REASON_PLAN_REFUNDED, REASON_PLAN_REFUNDED_HELD)
# Fin définitive de la cible (ECA-08-S3) : en cours de diffusion, ou constatée à la confirmation du paiement.
REASON_TARGET_ENDED = 'target_ended'
REASON_TARGET_UNAVAILABLE = 'target_unavailable'
# Motifs posés par le système : le personnel ne peut pas les saisir.
RESERVED_REASONS = frozenset(PLAN_REFUND_REASONS + (
    'refunded', 'payment_closed', 'no_payment', 'period_elapsed', REASON_TARGET_TAKEN, REASON_TARGET_ENDED,
    REASON_TARGET_UNAVAILABLE))
TARGET_TYPES = (Promotion.TARGET_OFFER, Promotion.TARGET_ORGANIZATION, Promotion.TARGET_EVENT, Promotion.TARGET_JOB,
                Promotion.TARGET_CAMPAIGN)
_RELEASE_REASON_RE = re.compile(r'^[a-z0-9_]{1,30}$')  # un code, jamais du texte libre (journal sans donnée personnelle)


def get_settings() -> PromotionsSettings:
    return PromotionsSettings.get_solo()


class PromotionsDisabled(CodedAPIException):
    def __init__(self):
        super().__init__("Les promotions sont momentanément indisponibles.", 'payments_disabled', 503)


# --- Catalogue ------------------------------------------------------------------------------------------------------

def _is_package_offered(package) -> bool:
    """Formule proposée (hors prix) : active, et pas une donnée de démonstration en production."""
    return package.is_active and not (package.is_demo and conf.environment() == 'production')


def is_package_purchasable(package, currency) -> bool:
    return _is_package_offered(package) and package.prices.filter(currency=currency).exists()


def serialize_package(package):
    prices = list(package.prices.order_by('currency'))
    return {
        'code': package.code, 'name': package.name, 'description': package.description,
        'duration_days': package.duration_days, 'is_demo': package.is_demo, 'credit_cost': package.credit_cost,
        'prices': [{'currency': p.currency, 'amount': str(p.amount)} for p in prices],
        'purchasable_currencies': [p.currency for p in prices if is_package_purchasable(package, p.currency)],
    }


def list_packages():
    packages = PromotionPackage.objects.filter(is_active=True).order_by('sort_order', 'code')
    if conf.environment() == 'production':
        packages = packages.exclude(is_demo=True)
    return [serialize_package(p) for p in packages]


# --- Achat ------------------------------------------------------------------------------------------------------------

class TargetTypeDisabled(CodedAPIException):
    def __init__(self):
        super().__init__("La promotion de ce type d'élément est momentanément indisponible.", 'target_type_disabled',
                         409)


def _authorized_target(user, ctx, kind, target_id):
    """Cible d'un autre domaine : propriété du contexte actif et hors corbeille (404 sinon), droit, puis
    interrupteur."""
    info = kind.read([target_id]).get(target_id)
    if info is None or info.is_removed or (info.owner_context_type, info.owner_context_id) != (ctx.type, ctx.id):
        raise NotFound("Cible introuvable.")
    identity_services.authorize_on(user, ctx.type, ctx.id, kind.capability)
    if not kind.is_open():
        raise TargetTypeDisabled()
    return info


def get_target(user, ctx, target_type, target_id):
    """Ce que l'écran d'achat doit savoir d'une cible avant de vendre : mêmes droits que l'achat."""
    plans_services.ensure_billing(ctx, 'purchase')
    kind = promotion_targets.KINDS.get(target_type)
    if kind is None:
        raise NotFound("Cible introuvable.")
    return _authorized_target(user, ctx, kind, target_id)


def get_target_name(target_type, target_id):
    """Nom d'une cible tenue par un autre domaine (statistiques, L1-14) ; `None` pour une offre ou une organisation."""
    kind = promotion_targets.KINDS.get(target_type)
    if kind is None:
        return None
    info = kind.read([target_id]).get(target_id)
    return info.title if info else kind.missing_name


def get_target_titles(promotions) -> dict:
    """`{(type, id): titre}` des cibles tenues par un autre domaine, une lecture par type (liste « Mes promotions »).
    Une cible disparue est absente ; offres et organisations ne sont pas concernées."""
    ids = {}
    for promotion in promotions:
        if promotion.target_type in promotion_targets.KINDS:
            ids.setdefault(promotion.target_type, set()).add(promotion.target_id)
    return {(target_type, info.id): info.title for target_type, wanted in ids.items()
            for info in promotion_targets.KINDS[target_type].read(list(wanted)).values()}


def _resolve_target(user, ctx, target_type, target_id, city_id, category_id, commune_id=None):
    """La cible appartient au contexte actif, peut être promue (404 sinon : aucun oracle d'existence) et le ciblage
    demandé peut la montrer."""
    if target_type == Promotion.TARGET_OFFER:
        offer = marketplace_services.get_offer(target_id)
        if offer is None or (offer.seller_context_type, offer.seller_context_id) != (ctx.type, ctx.id):
            raise NotFound("Cible introuvable.")
        identity_services.authorize_on(user, ctx.type, ctx.id, 'offer.edit')
        if not (offer.is_available and offer.seller_is_public) or offer.is_hidden_by_moderation:
            raise CodedAPIException("Cette offre n'est pas publique : elle ne peut pas être promue.",
                                    'target_not_promotable', 409)
    elif target_type == Promotion.TARGET_ORGANIZATION:
        if ctx.type != CONTEXT_ORGANIZATION or ctx.id != target_id:
            raise NotFound("Cible introuvable.")
        identity_services.authorize_on(user, ctx.type, ctx.id, 'org.edit_profile')
        if not identity_services.is_seller_context_public(ctx.type, ctx.id):
            raise CodedAPIException("Cette organisation n'est pas publique : elle ne peut pas être promue.",
                                    'target_not_promotable', 409)
    elif target_type in promotion_targets.KINDS:
        info = _authorized_target(user, ctx, promotion_targets.KINDS[target_type], target_id)
        if not info.is_promotable:
            raise CodedAPIException("Cet élément n'est pas public ou est terminé : il ne peut pas être promu.",
                                    'target_not_promotable', 409)
        # Même règle que `_info_matches` : la ville ET la commune de la cible sont comparées à la consultation.
        if (city_id is not None and city_id != info.city_id) \
                or (commune_id is not None and commune_id != info.commune_id):
            raise _targeting_unreachable()
        return
    else:
        raise CodedAPIException({'target_type': ["Type de cible inconnu."]}, 'invalid', 400)
    _ensure_targeting_reachable(target_type, target_id, city_id, category_id)


def _targeting_unreachable():
    return CodedAPIException(
        "Ce ciblage ne correspond pas à la ville, à la commune ou à la catégorie de l'élément : la promotion ne serait "
        "jamais affichée.", 'targeting_unreachable', 400)


def _ensure_targeting_reachable(target_type, target_id, city_id, category_id):
    """Jamais de vente d'un ciblage que la diffusion ne servirait pas : même règle que `_target_matcher`. Une commune
    n'est pas contrôlée ici : seule sa ville (déjà reportée dans `city_id`) doit être celle de la cible."""
    if city_id is None and category_id is None:
        return
    offers, organizations = {}, {}
    if target_type == Promotion.TARGET_OFFER:
        offers = marketplace_services.get_offers_by_ids([target_id])
    else:
        organizations = _public_organization_summaries([target_id])
    if not _target_matcher(offers, organizations, city_id, category_id)((target_type, target_id)):
        raise _targeting_unreachable()


def _find_commune(commune_id):
    """Commune du référentiel (avec sa ville), ou `None` (absente ou inconnue)."""
    return catalog_services.get_communes_by_ids([commune_id]).get(commune_id) if commune_id is not None else None


def _commune_outside_city():
    return CodedAPIException(
        {'commune_id': ["Cette commune n'appartient pas à la ville choisie."]}, 'invalid', 400)


def create_promotion(*, user, ctx, target_type, target_id, package_code, currency, city_id, category_id, method,
                     msisdn, idempotency_key, funding=Promotion.FUNDING_PAYMENT, commune_id=None):
    """Crée une promotion. Renvoie `(promotion, created)`.

    `funding=PAYMENT` : achat. Le prix vient de la base ; la promotion reste PENDING_PAYMENT jusqu'à la confirmation
    signée du fournisseur.
    `funding=CREDIT` : un crédit du plan paie la formule (`credit_cost`). La promotion naît ACTIVE, sans paiement, sans
    appel au fournisseur et à prix nul ; `method` et `msisdn` sont ignorés. La règle 7 est respectée : aucun paiement
    n'est déclaré réussi, le droit qui porte le crédit a été payé et confirmé à l'achat du plan.
    Autorisation d'abord (acheteur puis cible), crédit ensuite : un acteur sans permission ne voit jamais un refus de
    quota (règle 2).
    `commune_id` impose sa ville : elle est déduite si `city_id` est absent, et refusée si elle diffère."""
    plans_services.ensure_billing(ctx, 'purchase')
    if funding not in Promotion.FUNDINGS:
        raise CodedAPIException({'funding': ["Mode de financement inconnu."]}, 'invalid', 400)
    by_credit = funding == Promotion.FUNDING_CREDIT
    # La commune impose sa ville (déduite ici, avant la comparaison de rejeu ; une incohérence est refusée plus bas).
    commune = _find_commune(commune_id)
    if commune is not None and city_id is None:
        city_id = commune.city_id
    wanted = (target_type, target_id, package_code, currency, city_id, category_id, ctx.type, ctx.id, funding,
              commune_id)

    def replay(existing):
        if (existing.target_type, existing.target_id, existing.package_code, existing.currency, existing.city_id,
                existing.category_id, existing.owner_context_type, existing.owner_context_id,
                existing.funding, existing.commune_id) != wanted:
            raise payment_services.IdempotencyConflict()
        if existing.status == Promotion.PENDING_PAYMENT and (
                existing.payment_id is None or payment_services.needs_submission(existing.payment_id)) \
                and not _is_target_unavailable(existing):  # jamais de débit pour une cible qui ne sera pas servie
            # Le débit part maintenant : droits et cible sont revérifiés, comme à l'achat (retrait de rôle, restriction,
            # offre retirée depuis la première tentative). Promotions coupées : aucune retransmission.
            if not get_settings().promotions_enabled:
                raise PromotionsDisabled()
            _resolve_target(user, ctx, existing.target_type, existing.target_id, existing.city_id,
                            existing.category_id, existing.commune_id)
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
    if not (_is_package_offered(package) if by_credit else is_package_purchasable(package, currency)):
        raise CodedAPIException("Cette formule n'est pas disponible dans cette devise.", 'package_not_purchasable', 409)
    if by_credit and not package.credit_cost:
        raise CodedAPIException(
            "Cette formule ne peut pas être financée par un crédit.", 'package_not_creditable', 409)
    if city_id is not None and not catalog_services.city_exists(city_id):
        raise CodedAPIException({'city_id': ["Ville inconnue."]}, 'invalid', 400)
    if commune_id is not None:
        if commune is None:
            raise CodedAPIException({'commune_id': ["Commune inconnue."]}, 'invalid', 400)
        if commune.city_id != city_id:
            raise _commune_outside_city()
    if category_id is not None and target_type in promotion_targets.KINDS:
        # Le référentiel des catégories est celui des offres (ECA-08, V1).
        raise CodedAPIException(
            {'category_id': ["Ce type d'élément ne se cible pas par catégorie."]}, 'invalid', 400)
    if category_id is not None and not catalog_services.category_exists(category_id):
        raise CodedAPIException({'category_id': ["Catégorie inconnue."]}, 'invalid', 400)
    _resolve_target(user, ctx, target_type, target_id, city_id, category_id, commune_id)
    if not by_credit:
        payment_services.precheck_payment(purpose_type=states.PURPOSE_PROMOTION, currency=currency, method=method)

    fields = dict(
        target_type=target_type, target_id=target_id, owner_context_type=ctx.type, owner_context_id=ctx.id,
        buyer_id=user.pk, package=package, package_code=package.code, duration_days=package.duration_days,
        currency=currency, city_id=city_id, commune_id=commune_id, category_id=category_id,
        idempotency_key=idempotency_key, funding=funding,
    )
    lock_id = plans_services.holder_lock(ctx.type, ctx.id)
    with _journal_credit_refusal(user, ctx):
        with transaction.atomic():
            lock_row(HolderLock, lock_id)
            existing = Promotion.objects.filter(buyer_id=user.pk, idempotency_key=idempotency_key).first()
            if existing is None:
                # Relue sous le verrou : commune supprimée ou déplacée depuis le premier contrôle (ECA-08-C).
                # Risque accepté : sous MySQL la fenêtre de concurrence reste ouverte (le verrou porte sur le titulaire,
                # pas sur la commune).
                if commune_id is not None and not catalog_services.commune_belongs_to_city(commune_id, city_id):
                    raise _commune_outside_city()
                if by_credit:
                    # L'activation est immédiate : droits et cible sont revérifiés sous le verrou (retrait de rôle,
                    # suspension ou mise hors ligne survenus entre-temps).
                    plans_services.ensure_billing_on(user, ctx.type, ctx.id, 'purchase')
                    _resolve_target(user, ctx, target_type, target_id, city_id, category_id, commune_id)
                _ensure_no_open_promotion(target_type, target_id, city_id, category_id, commune_id)
                if by_credit:
                    promotion = _create_with_credit(user, ctx, package, fields)
                else:
                    promotion = Promotion.objects.create(
                        price_paid=package.prices.get(currency=currency).amount, **fields)
                    record_audit(user, 'PROMOTION_CREATED', target=promotion, context=ctx,
                                 details=f'package={package.code}; target={target_type}')
    if existing is not None:
        return replay(existing)
    if not by_credit:
        _pay(promotion, user, method, msisdn)
    promotion.refresh_from_db()
    return promotion, True


def _only_open(queryset):
    """Promotions « ouvertes » du queryset. Une promotion suspendue dont le crédit a été rendu, ou suspendue par le
    seul remboursement du plan, ne compte plus. De même une promotion suspendue sans avoir jamais été diffusée
    (remboursée avant activation) : sans échéance, elle compterait pour toujours. Une période écoulée ne compte plus,
    sans attendre la commande d'échéance (horaire) : elle n'est déjà plus diffusée et ne peut plus être ni suspendue
    ni reprise."""
    released = PromotionCreditUse.objects.filter(released_at__isnull=False).values('promotion_id')
    return queryset.filter(
        status__in=(Promotion.PENDING_PAYMENT, Promotion.ACTIVE, Promotion.SUSPENDED),
    ).exclude(status=Promotion.SUSPENDED, pk__in=released).exclude(
        status=Promotion.SUSPENDED, status_reason=REASON_PLAN_REFUNDED).exclude(
        status=Promotion.SUSPENDED, ends_at__isnull=True).exclude(ends_at__lte=timezone.now())


def _open_promotions(target_type, target_id, city_id, category_id, commune_id):
    """Promotions ouvertes qui occupent une cible pour un ciblage (voir `_only_open`)."""
    return _only_open(Promotion.objects.filter(
        target_type=target_type, target_id=target_id, city_id=city_id, category_id=category_id, commune_id=commune_id))


def communes_with_open_promotion(commune_ids) -> set:
    """Communes visées par une promotion ouverte : ni supprimables ni déplaçables (ECA-08-C)."""
    return set(_only_open(Promotion.objects.filter(commune_id__in=commune_ids)).values_list('commune_id', flat=True))


def _ensure_no_open_promotion(target_type, target_id, city_id, category_id, commune_id):
    """Une seule promotion en cours par cible et ciblage (voir `_open_promotions`)."""
    open_promotion = _open_promotions(target_type, target_id, city_id, category_id, commune_id).first()
    if open_promotion is not None:
        raise CodedAPIException(
            "Une promotion est déjà en cours pour cette cible et ce ciblage.", 'promotion_already_open', 409,
            extra={'promotion_id': str(open_promotion.id)})


def _create_with_credit(user, ctx, package, fields):
    """À appeler SOUS `HolderLock`. Impute `credit_cost` crédits sur les droits effectifs, celui qui expire le plus tôt
    d'abord (une ligne par droit), et crée la promotion ACTIVE ; `EntitlementDenied` si leur somme ne suffit pas (rien
    n'est écrit)."""
    now = timezone.now()
    allowance = plans_services.credit_allowance(ctx.type, ctx.id, now)
    shares = allowance.split(package.credit_cost)
    if shares is None:
        raise plans_services.credit_denied(ctx.type, ctx.id, allowance)
    promotion = Promotion.objects.create(
        price_paid=Decimal('0.00'), status=Promotion.ACTIVE, starts_at=now,
        ends_at=now + timedelta(days=package.duration_days), **fields)
    for lot, amount in shares:
        PromotionCreditUse.objects.create(entitlement=lot.entitlement, promotion=promotion, amount=amount)
    record_audit(user, 'PROMOTION_CREATED', target=promotion, context=ctx,
                 details=f'package={package.code}; target={promotion.target_type}; funding={promotion.funding}')
    remaining = 'unlimited' if allowance.unlimited else allowance.remaining - package.credit_cost
    for lot, amount in shares:
        _audit('PROMOTION_CREDIT_USED', promotion,
               f'promotion={promotion.id}; entitlement={lot.entitlement.pk}; amount={amount}; remaining={remaining}',
               actor=user)
    _audit('PROMOTION_ACTIVATED', promotion, f'package={package.code}; funding={promotion.funding}', actor=user)
    return promotion


@contextmanager
def _journal_credit_refusal(actor, ctx):
    """Enveloppe la transaction : un crédit insuffisant est journalisé (`ENTITLEMENT_LIMIT_REACHED`, règle 12) APRÈS
    l'annulation de la transaction, au plus une fois par (titulaire, capacité) et par fenêtre, puis relancé tel quel."""
    try:
        yield
    except quotas.EntitlementDenied as denial:
        entitlement = denial.extra['entitlement']
        if quotas.claim_limit_reached_audit(ctx.type, ctx.id, entitlement['capability']):
            record_audit(
                actor, 'ENTITLEMENT_LIMIT_REACHED', context=(ctx.type, ctx.id),
                details=(f"capability={entitlement['capability']}; limit={entitlement['limit']}; "
                         f"used={entitlement['used']}; operation=create_promotion"))
        raise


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
        if (promotion.status != Promotion.PENDING_PAYMENT and not reopen) \
                or promotion.status_reason == REASON_TARGET_TAKEN:
            return  # événement rejoué ou promotion déjà traitée : aucun second effet
        now = timezone.now()
        # Confirmation livrée après le remboursement total (reprise tardive) : `on_refund_changed` n'a alors trouvé
        # aucune promotion active. Elle n'est jamais diffusée : suspendue, sans période, donc non reprenable (ECA-03-R2).
        if payment_services.get_refund_summary(payment.id)['scope'] == 'total':
            Promotion.objects.filter(pk=promotion.pk, status=promotion.status).update(
                status=Promotion.SUSPENDED, status_reason='refunded', suspended_at=now, payment_id=payment.id)
            _audit('PROMOTION_SUSPENDED', promotion, f'reason=refunded_before_activation; payment={payment.id}')
            return
        # Cible terminée, disparue, retirée du public ou devenue impossible à servir (rubrique coupée, ciblage qui ne
        # correspond plus) entre l'achat et la confirmation, ou promotions coupées : jamais diffusée, remboursement à
        # approuver.
        if not get_settings().promotions_enabled or _is_target_unavailable(promotion):
            Promotion.objects.filter(pk=promotion.pk, status=promotion.status).update(
                status=Promotion.SUSPENDED, status_reason=REASON_TARGET_UNAVAILABLE, suspended_at=now,
                payment_id=payment.id)
            _audit('PROMOTION_SUSPENDED', promotion, f'reason={REASON_TARGET_UNAVAILABLE}; payment={payment.id}')
            payment_services.flag_unserved(payment, detail=REASON_TARGET_UNAVAILABLE)
            _notify_buyer(promotion, "Promotion non diffusée",
                          "La promotion n'était plus possible à la confirmation du paiement (élément indisponible ou "
                          "promotions interrompues) : elle n'a pas été diffusée. Le remboursement doit être approuvé par "
                          "notre équipe.")
            return
        # Confirmation tardive alors qu'une autre promotion occupe la cible (rachat, ou suspension par le personnel) :
        # l'activer doublerait la diffusion ou contournerait la suspension. Rien n'est servi : cas de rapprochement et
        # remboursement à approuver. Le motif reste sur la promotion : elle ne sera pas activée par un rejeu.
        other = _open_promotions(promotion.target_type, promotion.target_id, promotion.city_id,
                                 promotion.category_id, promotion.commune_id).exclude(pk=promotion.pk).first()
        if other is not None:
            Promotion.objects.filter(pk=promotion.pk, status=promotion.status).update(
                status=Promotion.CANCELLED, status_reason=REASON_TARGET_TAKEN, payment_id=payment.id)
            _audit('PROMOTION_CANCELLED', promotion,
                   f'reason={REASON_TARGET_TAKEN}; payment={payment.id}; other={other.id}')
            payment_services.flag_unserved(payment, detail=REASON_TARGET_TAKEN)
            return
        Promotion.objects.filter(pk=promotion.pk, status=promotion.status).update(
            status=Promotion.ACTIVE, status_reason='', starts_at=now, ends_at=now + timedelta(days=promotion.duration_days),
            payment_id=payment.id)
        _audit('PAYMENT_LATE_CONFIRMATION_APPLIED' if reopen else 'PROMOTION_ACTIVATED', promotion,
               f'package={promotion.package_code}')


def _is_target_ended(promotion) -> bool:
    """Fin sans retour selon le domaine de la cible (annulée, supprimée, disparue…) : reprise impossible."""
    kind = promotion_targets.KINDS.get(promotion.target_type)
    if kind is None:
        return False
    info = kind.read([promotion.target_id]).get(promotion.target_id)
    return info is None or info.is_ended


def _is_target_unavailable(promotion) -> bool:
    """La cible ne serait pas servie maintenant (terminée, disparue, corbeille, propriétaire non public, rubrique
    coupée ou type non ouvert à la promotion, ville ou commune qui ne correspond plus au ciblage) : on n'encaisse pas et
    on n'active pas. Cibles du registre seulement."""
    kind = promotion_targets.KINDS.get(promotion.target_type)
    if kind is None:
        return False
    if not kind.is_open():
        return True
    info = kind.read([promotion.target_id]).get(promotion.target_id)
    return (info is None or not info.is_promotable
            or (promotion.city_id is not None and promotion.city_id != info.city_id)
            or (promotion.commune_id is not None and promotion.commune_id != info.commune_id))


def on_target_ended(target_type, target_id, occurred_at=None):
    """Fin définitive d'une cible (événement annulé ou supprimé, emploi supprimé, campagne clôturée) : ses promotions en
    cours sont suspendues, non reprenables. Un paiement encaissé ouvre un cas à examiner par le personnel ; ni
    remboursement ni restitution de crédit automatiques (règles 8 et 9). L'acheteur est averti. Une promotion payée déjà
    suspendue, non échue, garde son motif mais ouvre le même cas. Rejeu sans effet.

    `occurred_at` : date de l'événement de domaine. Le terme d'une promotion se compare à elle, pas à l'heure du
    traitement : une livraison tardive signale encore une cible disparue avant le terme, même si la promotion est
    depuis passée `EXPIRED` (son état n'est alors pas réécrit)."""
    if target_id is None:
        return
    occurred_at = occurred_at or timezone.now()
    # Les promotions en attente sont prises aussi : une confirmation concurrente peut les activer avant le verrou.
    candidates = Promotion.objects.filter(
        target_type=target_type, target_id=target_id,
        status__in=(Promotion.PENDING_PAYMENT, Promotion.ACTIVE, Promotion.SUSPENDED, Promotion.EXPIRED))
    for promotion in list(candidates):
        lock_id = plans_services.holder_lock(promotion.owner_context_type, promotion.owner_context_id)
        with transaction.atomic():
            lock_row(HolderLock, lock_id)
            now = timezone.now()
            suspended = Promotion.objects.filter(
                pk=promotion.pk, status=Promotion.ACTIVE, ends_at__gt=occurred_at).update(
                status=Promotion.SUSPENDED, status_reason=REASON_TARGET_ENDED, suspended_at=now)
            current = Promotion.objects.get(pk=promotion.pk)
            paid = current.funding == Promotion.FUNDING_PAYMENT and current.payment_id is not None
            if not suspended and _credit_expired_before_the_news(current, occurred_at):
                # Le motif seul est réécrit : il rend le crédit restituable par le personnel (`release_credit`).
                Promotion.objects.filter(pk=current.pk, status=Promotion.EXPIRED).update(
                    status_reason=REASON_TARGET_ENDED)
                _audit('PROMOTION_TARGET_ENDED', current, f'reason={REASON_TARGET_ENDED}; status={current.status}')
                _notify_target_ended(current, paid)
                continue
            if suspended:
                _audit('PROMOTION_SUSPENDED', current, f'reason={REASON_TARGET_ENDED}')
            elif not (paid and current.status in (Promotion.SUSPENDED, Promotion.EXPIRED)
                      and current.ends_at and current.ends_at > occurred_at
                      and current.status_reason not in (REASON_TARGET_ENDED, 'refunded')
                      and payment_services.get_refund_summary(current.payment_id)['scope'] != 'total'):
                continue
            opened = paid and payment_services.flag_for_review(
                current.payment_id, 'PROMOTION_TARGET_ENDED', REASON_TARGET_ENDED)
            if suspended or opened:
                _notify_target_ended(current, paid)


def _credit_expired_before_the_news(promotion, occurred_at) -> bool:
    """Promotion à crédit que la commande d'échéance a passée `EXPIRED` avant la livraison tardive de la fin de sa cible,
    survenue avant le terme (ECA-08-X). Fausse si le crédit a déjà été rendu, ou si la promotion a fini suspendue
    (sanction, plan remboursé) : ce motif-là ne rend jamais un crédit."""
    return (promotion.funding == Promotion.FUNDING_CREDIT and promotion.status == Promotion.EXPIRED
            and promotion.status_reason == 'period_elapsed' and promotion.suspended_at is None
            and bool(promotion.ends_at) and promotion.ends_at > occurred_at
            and not PromotionCreditUse.objects.filter(promotion=promotion, released_at__isnull=False).exists())


def _notify_buyer(promotion, title, content):
    if not identity_services.get_full_names([promotion.buyer_id]):
        return  # compte supprimé : la suspension reste
    notifications_services.notify(
        user_id=promotion.buyer_id, notification_type=notifications_services.SYSTEM, title=title, content=content,
        link=f'/billing/promotions/{promotion.id}',
        context=(promotion.owner_context_type, promotion.owner_context_id))


def _notify_target_ended(promotion, paid):
    follow_up = ("Notre équipe examine votre paiement ; aucun remboursement n'est automatique." if paid
                 else "Le crédit utilisé n'est pas rendu automatiquement ; contactez le support.")
    ended = promotion_targets.KINDS[promotion.target_type].ended_text
    _notify_buyer(promotion, "Promotion arrêtée",
                  f"{ended} : votre promotion « Sponsorisé » n'est plus diffusée. {follow_up}")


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


def on_plan_refunded(payload):
    """Remboursement TOTAL confirmé d'un plan : les promotions non terminées qui ont consommé au moins un crédit de ses
    droits sont suspendues (décision du 28/12/2026). Le crédit n'est pas rendu. Un remboursement partiel ne change
    rien ; les promotions payées à l'unité ou financées par d'autres droits ne sont pas touchées.

    À appeler APRÈS `plans_services.on_refund_changed` : le droit est alors suspendu et ne peut plus financer de
    promotion. Une promotion déjà suspendue par le personnel prend le motif `plan_refunded_held` : elle ne peut plus
    être reprise et bloque toujours sa cible (l'ancien motif reste au journal). Rejeu sans effet."""
    if payload.get('purpose_type') != states.PURPOSE_PLAN or payload.get('refund_status') != states.R_REFUNDED \
            or not payload.get('is_full'):
        return
    purchase_id = parse_uuid(payload.get('purpose_id'))
    entitlement = Entitlement.objects.filter(purchase_id=purchase_id).first() if purchase_id else None
    if entitlement is None:
        return
    lock_id = plans_services.holder_lock(entitlement.holder_type, entitlement.holder_id)
    with transaction.atomic():
        lock_row(HolderLock, lock_id)
        now = timezone.now()
        # Les deux conditions sur `credit_uses` dans le même `filter` : elles portent sur la même ligne de crédit.
        affected = Promotion.objects.filter(
            status__in=(Promotion.ACTIVE, Promotion.SUSPENDED), ends_at__gt=now,
            credit_uses__entitlement__purchase_id=purchase_id, credit_uses__released_at__isnull=True,
        ).exclude(status_reason__in=PLAN_REFUND_REASONS).distinct()
        for promotion in list(affected):
            held = promotion.status == Promotion.SUSPENDED
            reason = REASON_PLAN_REFUNDED_HELD if held else REASON_PLAN_REFUNDED
            details = (f"reason={reason}; purchase={purchase_id}; "
                       f"refund={parse_uuid(payload.get('refund_id'))}")
            if held:
                details += f'; previous_reason={promotion.status_reason}'
            if Promotion.objects.filter(pk=promotion.pk, status=promotion.status).update(
                    status=Promotion.SUSPENDED, status_reason=reason,
                    suspended_at=promotion.suspended_at or now):
                _audit('PROMOTION_SUSPENDED', promotion, details)


# --- Personnel : suspension et reprise (journalisées) ----------------------------------------------------------------------

def _ensure_moderator(actor):
    if actor is None or not actor.is_active or not actor.has_perm('payments.change_promotion'):
        raise CodedAPIException("Action réservée au personnel.", 'DENY_PERMISSION', 403)


def suspend_promotion(promotion_id, actor, reason_code):
    """Suspend une promotion active (contenu non conforme, litige…). Sans effet sur le paiement ni sur le
    classement organique. Aucune donnée personnelle dans le motif : un code court, hors motifs réservés au système."""
    _ensure_moderator(actor)
    reason_code = reason_code or 'staff'
    if not _RELEASE_REASON_RE.fullmatch(reason_code) or reason_code in RESERVED_REASONS:
        raise CodedAPIException(
            {'reason_code': ["Code attendu : minuscules, chiffres et _ (30 au plus), hors codes du système."]},
            'invalid', 400)
    promotion = Promotion.objects.filter(pk=promotion_id).first()
    if promotion is None:
        raise NotFound("Promotion introuvable.")
    lock_id = plans_services.holder_lock(promotion.owner_context_type, promotion.owner_context_id)
    with transaction.atomic():
        lock_row(HolderLock, lock_id)
        now = timezone.now()
        # Une période écoulée n'est plus suspendable : elle ne bloque plus sa cible et rien n'est plus diffusé.
        if Promotion.objects.filter(pk=promotion.pk, status=Promotion.ACTIVE, ends_at__gt=now).update(
                status=Promotion.SUSPENDED, status_reason=reason_code, suspended_at=now) == 0:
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
        if PromotionCreditUse.objects.filter(promotion_id=promotion.pk, released_at__isnull=False).exists():
            raise CodedAPIException("Le crédit de cette promotion a été rendu : elle ne peut pas être reprise.",
                                    'promotion_not_reinstatable', 409)
        if Promotion.objects.filter(pk=promotion.pk, status_reason__in=PLAN_REFUND_REASONS).exists():
            raise CodedAPIException(
                "Le plan qui a financé cette promotion a été remboursé : elle ne peut pas être reprise.",
                'promotion_not_reinstatable', 409)
        current = Promotion.objects.get(pk=promotion.pk)
        if current.status_reason in (REASON_TARGET_ENDED, REASON_TARGET_UNAVAILABLE) or _is_target_ended(current):
            raise CodedAPIException("L'élément promu est terminé : cette promotion ne peut pas être reprise.",
                                    'promotion_not_reinstatable', 409)
        kind = promotion_targets.KINDS.get(current.target_type)
        if kind is not None and not kind.is_open():  # reprendre, c'est rediffuser
            raise TargetTypeDisabled()
        if Promotion.objects.filter(pk=promotion.pk, status=Promotion.SUSPENDED, ends_at__gt=timezone.now()).update(
                status=Promotion.ACTIVE, status_reason='', suspended_at=None) == 0:
            raise CodedAPIException("Cette promotion ne peut pas être reprise.", 'promotion_not_reinstatable', 409)
        _audit('PROMOTION_REINSTATED', promotion, actor=actor)
    promotion.refresh_from_db()
    return promotion


def release_credit(promotion, *, actor, reason_code='platform_error') -> list:
    """Rend les crédits d'une promotion à la suite d'une ERREUR DE LA PLATEFORME (geste du personnel, journalisé). Une
    suspension ou une échéance ne rendent jamais un crédit, sauf si la cible a disparu avant le terme (motif
    `target_ended`), même traité ou restitué après ce terme. Aucun argent n'est en jeu (règle 9). Renvoie les lignes
    rendues : toutes celles dont le droit est encore actif (le crédit d'un droit échu ou suspendu a expiré avec lui).

    Refusé (409) : promotion expirée ; promotion encore diffusée (la suspendre d'abord : sinon le même crédit servirait
    deux fois) ; promotion sans crédit ou déjà restituée ; plus aucun droit actif. L'état de la promotion n'est pas
    réécrit ; après restitution elle ne peut plus être reprise."""
    _ensure_moderator(actor)
    if not _RELEASE_REASON_RE.fullmatch(reason_code or ''):
        raise CodedAPIException({'reason_code': ["Code attendu : minuscules, chiffres et _ (30 au plus)."]},
                                'invalid', 400)
    lock_id = plans_services.holder_lock(promotion.owner_context_type, promotion.owner_context_id)
    with transaction.atomic():
        lock_row(HolderLock, lock_id)
        current = Promotion.objects.get(pk=promotion.pk)
        uses = list(PromotionCreditUse.objects.select_related('entitlement').filter(promotion=current).order_by(
            'entitlement__expires_at', 'entitlement_id'))
        if not uses:
            raise CodedAPIException("Cette promotion n'a pas été financée par un crédit.", 'no_credit_to_release', 409)
        now = timezone.now()
        # Une période écoulée vaut expiration, que la commande d'échéance soit déjà passée ou non. Exception : cible
        # disparue avant le terme.
        ended_early = current.status_reason == REASON_TARGET_ENDED
        if not ended_early and (current.status == Promotion.EXPIRED or current.ends_at <= now):
            raise CodedAPIException("Cette promotion est expirée : son crédit n'est plus restituable.",
                                    'promotion_expired', 409)
        if current.status != Promotion.SUSPENDED and not (ended_early and current.status == Promotion.EXPIRED):
            raise CodedAPIException("Suspendez d'abord la promotion avant de rendre son crédit.",
                                    'promotion_still_active', 409)
        returnable = [
            use for use in uses
            if use.released_at is None and use.entitlement.status == Entitlement.ACTIVE
            and use.entitlement.starts_at <= now < use.entitlement.expires_at
        ]
        if not returnable:
            if any(use.released_at is not None for use in uses):
                raise CodedAPIException("Le crédit de cette promotion a déjà été rendu.",
                                        'credit_already_released', 409)
            raise CodedAPIException("Le droit qui portait ce crédit n'est plus actif : le crédit a expiré avec lui.",
                                    'credit_expired', 409)
        PromotionCreditUse.objects.filter(pk__in=[use.pk for use in returnable], released_at__isnull=True).update(
            released_at=now, updated_at=now)
        allowance = plans_services.credit_allowance(current.owner_context_type, current.owner_context_id, now)
        remaining = 'unlimited' if allowance.unlimited else allowance.remaining
        for use in returnable:
            use.released_at = now
            _audit('PROMOTION_CREDIT_RELEASED', current,
                   f'promotion={current.id}; entitlement={use.entitlement_id}; amount={use.amount}; '
                   f'remaining={remaining}; reason_code={reason_code}', actor=actor)
    return returnable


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
    due = Promotion.objects.filter(status__in=(Promotion.ACTIVE, Promotion.SUSPENDED), ends_at__lte=now)
    # Le motif de fin de cible est conservé : il laisse le crédit restituable.
    kept = due.filter(status_reason=REASON_TARGET_ENDED).update(status=Promotion.EXPIRED)
    # Exclu aussi ici : une fin de cible peut être enregistrée entre les deux écritures.
    return kept + due.exclude(status_reason=REASON_TARGET_ENDED).update(
        status=Promotion.EXPIRED, status_reason='period_elapsed')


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

def _active_promotions(now, city_id, category_id, commune_id, target_types):
    qs = Promotion.objects.filter(
        status=Promotion.ACTIVE, starts_at__lte=now, ends_at__gt=now, target_type__in=target_types)
    if city_id is not None:
        qs = qs.filter(city_id__isnull=True) | qs.filter(city_id=city_id)
    if category_id is not None:
        qs = qs.filter(category_id__isnull=True) | qs.filter(category_id=category_id)
    # Commune : strict (ECA-08, Q1). Sans consultation de cette commune, une promotion qui la cible n'est pas servie.
    if commune_id is None:
        qs = qs.filter(commune_id__isnull=True)
    else:
        qs = qs.filter(commune_id__isnull=True) | qs.filter(commune_id=commune_id)
    return list(qs.order_by('created_at'))


def sponsored_slots(*, city_id=None, category_id=None, limit=None, exclude_ids=(), rng=None, now=None,
                    commune_id=None, surface=promotion_targets.SURFACE_MARKETPLACE) -> list:
    """Emplacements sponsorisés pour un contexte de résultats. Chaque entrée porte `sponsored: True` et le libellé
    « Sponsorisé » : le front ne peut pas la confondre avec un résultat organique. Une cible qui n'est plus publique
    (offre retirée, vendeur suspendu…) n'est jamais servie. Ordre aléatoire équitable entre les promotions.
    La consultation d'une commune vaut consultation de sa ville ; commune inconnue ou hors de la ville demandée : aucun
    emplacement (un filtre incohérent ne s'élargit jamais).
    La CIBLE doit aussi correspondre à la ville et à la catégorie consultées (CDC §3.5), quel que soit le ciblage
    acheté. Sur `marketplace`, la commune ne filtre que le ciblage : la commune de la cible n'est pas comparée. Sur les
    autres surfaces, la commune de la cible doit aussi être la commune consultée, et `category_id` désigne une catégorie
    propre au domaine de la cible. Une cible n'apparaît que sur sa surface ; interrupteur coupé : aucun emplacement."""
    now = now or timezone.now()
    cfg = get_settings()
    target_types = promotion_targets.SURFACES.get(surface)
    if not cfg.promotions_enabled or target_types is None:
        return []
    target_types = [t for t in target_types
                    if t not in promotion_targets.KINDS or promotion_targets.KINDS[t].is_open()]
    if commune_id is not None:
        commune = _find_commune(commune_id)
        if commune is None or (city_id is not None and city_id != commune.city_id):
            return []
        city_id = commune.city_id
    cap = min(limit, cfg.max_sponsored_per_page) if limit else cfg.max_sponsored_per_page
    promotions = _active_promotions(now, city_id, category_id, commune_id, target_types)
    excluded = {str(x) for x in exclude_ids}
    offers = marketplace_services.get_offers_by_ids([p.target_id for p in promotions if p.target_type == Promotion.TARGET_OFFER])
    organizations = _public_organization_summaries(
        [p.target_id for p in promotions if p.target_type == Promotion.TARGET_ORGANIZATION])
    infos = {}
    for target_type, kind in promotion_targets.KINDS.items():
        ids = [p.target_id for p in promotions if p.target_type == target_type]
        if ids:
            infos.update({(target_type, pk): info for pk, info in kind.read(ids).items()})
    matches = _target_matcher(offers, organizations, city_id, category_id)
    shuffled = list(promotions)
    (rng or random).shuffle(shuffled)
    slots, seen = [], set()
    for promotion in shuffled:
        if len(slots) >= cap:
            break
        key = (promotion.target_type, promotion.target_id)
        if key in seen or str(promotion.target_id) in excluded:
            continue
        if promotion.target_type in promotion_targets.KINDS:
            info = infos.get(key)
            item = _info_slot(promotion, info) if info and _info_matches(info, city_id, commune_id, category_id) else None
        else:
            item = _slot(promotion, offers, organizations)
            item = item if item and matches(key) else None
        if item is None:
            continue
        seen.add(key)
        slots.append(item)
    return slots


def _target_matcher(offers, organizations, city_id, category_id):
    """Prédicat `(target_type, target_id)` : la cible correspond-elle à la ville et à la catégorie consultées ? Offre :
    la ville de sa commune et sa catégorie. Organisation : la ville de son profil (à défaut, celle de sa commune) et
    l'une de ses catégories liées. Une
    donnée absente ne correspond à aucun filtre. Lectures par lot, et seulement si un filtre les demande."""
    communes, organization_categories = {}, {}
    if city_id is not None:
        communes = catalog_services.get_communes_by_ids(
            [offer.commune_id for offer in offers.values()]
            + [org.commune_id for org in organizations.values() if org.city_id is None])
    if category_id is not None and organizations:
        organization_categories = identity_services.get_category_ids_by_organization_ids(organizations)

    def matches(key):
        target_type, target_id = key
        if target_type == Promotion.TARGET_OFFER:
            offer = offers[target_id]
            commune = communes.get(offer.commune_id)
            target_city, categories = commune.city_id if commune else None, (offer.category_id,)
        else:
            organization = organizations[target_id]
            commune = communes.get(organization.commune_id)
            target_city = organization.city_id or (commune.city_id if commune else None)
            categories = organization_categories.get(target_id, ())
        return (city_id is None or target_city == city_id) and (category_id is None or category_id in categories)

    return matches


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


def _info_matches(info, city_id, commune_id, category_id) -> bool:
    return ((city_id is None or info.city_id == city_id) and (commune_id is None or info.commune_id == commune_id)
            and (category_id is None or info.category_id == category_id))


def _slot_base(promotion):
    return {'sponsored': True, 'label': SPONSORED_LABEL, 'promotion_id': str(promotion.id),
            'target_type': promotion.target_type, 'target_id': str(promotion.target_id)}


def _info_slot(promotion, info):
    if not info.is_promotable:
        return None
    return {**_slot_base(promotion), 'title': info.title, 'image_url': info.image_url, 'date': info.date,
            'seller': {'type': info.owner_context_type, 'id': str(info.owner_context_id)}}


def _slot(promotion, offers, organizations):
    base = _slot_base(promotion)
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
    """Intercale les emplacements : un seul après chaque bloc de `every_n` résultats organiques (au plus 1 sur N),
    jamais avant le premier bloc complet. Exception (ECA-08, Q2) : une liste de 1 à `every_n - 1` résultats reçoit UN
    seul emplacement, en fin de liste. `organic` est donc la liste entière (ou un bloc d'au moins `every_n` résultats),
    pas la dernière page d'une liste plus longue. Les résultats organiques gardent leur ordre et leur contenu."""
    every_n = every_n or get_settings().sponsored_every_n
    result, queue = [], list(sponsored)
    for index, item in enumerate(organic, start=1):
        result.append(item)
        if index % every_n == 0 and queue:
            result.append(queue.pop(0))
    if 0 < len(organic) < every_n and queue:
        result.append(queue.pop(0))
    return result
