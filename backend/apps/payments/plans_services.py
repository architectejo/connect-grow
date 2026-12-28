"""Plans et droits commerciaux (L1-11) : catalogue, achat, activation, limites effectives.

Règle 2 : un plan ouvre des capacités (quotas, niveau d'analytics), JAMAIS une permission, un rôle ni une
vérification (règle 3) : aucune fonction de ce module n'écrit dans `identity` ; elle n'y lit que pour AUTORISER
l'acheteur et pour compter l'occupation d'un quota (membres actifs d'une organisation, `count_active_members`), comme
elle lit `marketplace` pour les offres actives. Règle 7 : un droit ne devient ACTIF que par l'événement
`payments.payment_succeeded` (le retour d'écran et la réponse de création ne l'activent jamais). Les paiements passent
par `payments.services` (sens unique : le moteur ne connaît pas les plans).
"""
import logging
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Optional

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Prefetch, Q, Subquery, Sum
from django.utils import timezone
from rest_framework.exceptions import NotFound

from apps.common.contexts import CONTEXT_ORGANIZATION, DENY_PERMISSION, ContextDenied
from apps.common.exception_handler import CodedAPIException
from apps.common.locking import lock_row
from apps.identity import capabilities as identity_capabilities
from apps.identity import services as identity_services
from apps.marketplace import services as marketplace_services
from apps.moderation.services import record_audit
from apps.platform_core import quotas
from apps.platform_core.registry import PermanentEventError

from . import conf, services as payment_services, states
from .models import (
    Capability, Entitlement, EntitlementHistory, EntitlementsSettings, HolderLock, Product, ProductVersion,
    ProductVersionCapability, PromotionCreditUse, Purchase,
)

logger = logging.getLogger(__name__)

CAP_PUB_LISTING = 'CAP-PUB-LISTING'
CAP_PROMO_CREDIT = 'CAP-PROMO-CREDIT'
CAP_ANALYTICS = 'CAP-ANALYTICS'
CAP_TEAM_MEMBER = 'CAP-TEAM-MEMBER'
LEVEL_ORDER = ('BASIC', 'STANDARD', 'ADVANCED')
ORGANIZATION_ONLY = frozenset({CAP_TEAM_MEMBER})
# Quotas en mode STOCK appliqués par la passerelle `platform_core.quotas` : leur ligne doit exister dans le socle
# gratuit, sinon le quota s'ouvre sans bruit (contrôle `payments.W001`). Les crédits (mode FLOW) n'y passent pas.
BASELINE_COUNT_CAPABILITIES = (CAP_PUB_LISTING, CAP_TEAM_MEMBER)
HOLDER_TYPES = ('USER', 'PROVIDER', 'ORGANIZATION')
ORPHAN_PURCHASE_MINUTES = 30
UPGRADE_RANKS_CACHE_SECONDS = 60  # comme `GET /entitlements/plans/` (Cache-Control max-age=60)


# --- Autorisation (jamais déduite d'un plan) ------------------------------------------------------------------

def _billing_capability(kind):
    return f'billing.{kind}'


def _role_allows(role, kind):
    return role == identity_capabilities.ROLE_OWNER or (kind == 'view' and role == identity_capabilities.ROLE_ADMIN)


def ensure_billing(ctx, kind):
    """`kind` : `purchase` (propriétaire) ou `view` (propriétaire et administrateur). Dès que `identity` déclare
    `billing.*` (tâche E0), la matrice officielle prend le relais ; en attendant, repli par rôle. Aucun plan n'y
    intervient. Les contextes personnel et prestataire : le titulaire a les deux."""
    capability = _billing_capability(kind)
    if capability in identity_capabilities.CAPABILITIES:
        identity_services.authorize(ctx, capability)
        return ctx
    if ctx.type == CONTEXT_ORGANIZATION and not (
            _role_allows(ctx.role, kind) and ctx.scope_type == identity_capabilities.SCOPE_ORGANIZATION):
        raise ContextDenied(DENY_PERMISSION)
    return ctx


def ensure_billing_on(user, holder_type, holder_id, kind):
    """Autorisation par objet d'après le contexte détenteur (jamais l'en-tête). 404 pour un tiers."""
    capability = _billing_capability(kind)
    resolver = capability if capability in identity_capabilities.CAPABILITIES else (
        # Propriétaire et administrateur, lisible même organisation suspendue, jamais par un compte restreint.
        'org.view_restrictions' if holder_type == CONTEXT_ORGANIZATION else 'offer.view_internal')
    try:
        ctx = identity_services.authorize_on(user, holder_type, holder_id, resolver)
        ensure_billing(ctx, kind)
    except ContextDenied:
        raise NotFound("Introuvable.") from None
    return ctx


# --- Catalogue ---------------------------------------------------------------------------------------------------

def published_version(product):
    return product.versions.filter(status=ProductVersion.STATUS_PUBLISHED).order_by('-version').first()


def _sale_open(product, version, holder_type=None) -> bool:
    """Conditions de vente hors prix (aucune requête) : produit payant actif, version publiée avec une période,
    titulaire éligible, et pas une donnée de démonstration en production."""
    if product.is_free or not product.is_active or version is None or not version.period_days:
        return False
    if product.is_demo and conf.environment() == 'production':
        return False
    return holder_type is None or holder_type in (version.eligible_holder_types or [])


def is_purchasable(product, version, currency, holder_type=None) -> bool:
    """Achetable : conditions de vente (`_sale_open`) et prix dans la devise."""
    return _sale_open(product, version, holder_type) and version.prices.filter(currency=currency).exists()


def _caps_of(version):
    return list(version.capabilities.select_related('capability').order_by('capability__code'))


def serialize_plan(product, version):
    prices = list(version.prices.order_by('currency'))
    return {
        'code': product.code, 'family': product.family, 'name': version.name, 'description': version.description,
        'version': version.version, 'period_days': version.period_days,
        'eligible_holder_types': list(version.eligible_holder_types or []),
        'is_demo': product.is_demo,
        'prices': [{'currency': p.currency, 'amount': str(p.amount)} for p in prices],
        'purchasable_currencies': [p.currency for p in prices if is_purchasable(product, version, p.currency)],
        'capabilities': [_serialize_limit(c) for c in _caps_of(version)],
    }


def _serialize_limit(pvc):
    return {
        'code': pvc.capability.code, 'label': pvc.capability.label, 'limit_type': pvc.capability.limit_type,
        'limit': pvc.limit_int, 'unlimited': pvc.unlimited, 'level': pvc.level_code or None,
        'provisional': pvc.is_provisional,
    }


def list_plans(holder_type=None, currency=None):
    """Plans vendables (le gratuit n'est pas listé : il apparaît dans le récapitulatif des droits)."""
    hide_demo = conf.environment() == 'production'
    out = []
    for product in Product.objects.filter(is_active=True, is_free=False).order_by('sort_order', 'code'):
        version = published_version(product)
        if version is None or (product.is_demo and hide_demo):
            continue
        if holder_type and holder_type not in (version.eligible_holder_types or []):
            continue
        if currency and not version.prices.filter(currency=currency).exists():
            continue
        out.append(serialize_plan(product, version))
    return out


# --- Limites effectives (lecture seule : rien n'est supprimé en cas de rétrogradation) -------------------------------

def _effective_entitlements(holder_type, holder_id, now=None):
    now = now or timezone.now()
    return list(Entitlement.objects.filter(
        holder_type=holder_type, holder_id=holder_id, status=Entitlement.ACTIVE, starts_at__lte=now, expires_at__gt=now,
    ).select_related('product_version__product'))


def _free_versions():
    """Versions candidates au socle gratuit : la première est la version publiée la plus récente du premier produit
    gratuit actif dans l'ordre du back-office (`sort_order`, puis code, comme `list_plans`). Plusieurs produits
    gratuits actifs sont une erreur de configuration signalée par `payments.W001`."""
    return ProductVersion.objects.filter(
        product__is_free=True, product__is_active=True, status=ProductVersion.STATUS_PUBLISHED,
    ).order_by('product__sort_order', 'product__code', '-version')


def _free_version_id():
    """Sous-requête de l'identifiant de la version du socle gratuit (jamais lue à part : aucune requête de plus)."""
    return Subquery(_free_versions().values('pk')[:1])


def _limit_sources(holder_type, holder_id, now=None, codes=None) -> dict:
    """`{code: [(ligne, produit, version, droit | None, socle ?)]}` : lignes de limite du socle gratuit puis des droits
    effectifs du titulaire, dans cet ordre (à rang égal, le socle l'emporte). Deux requêtes (droits, lignes), quel que
    soit le nombre de droits."""
    entitlements = _effective_entitlements(holder_type, holder_id, now)
    held = {ent.product_version_id for ent in entitlements}
    rows = ProductVersionCapability.objects.filter(
        Q(version_id__in=list(held)) | Q(version_id=_free_version_id()),
    ).select_related('capability', 'version__product').order_by('capability__code')
    if codes is not None:
        rows = rows.filter(capability__code__in=list(codes))
    by_version = {}
    for pvc in rows:
        by_version.setdefault(pvc.version_id, []).append(pvc)
    sources = {}
    for version_id, lines in by_version.items():
        if version_id not in held:  # seule la sous-requête du socle a pu retenir cette version
            for pvc in lines:
                sources.setdefault(pvc.capability.code, []).append((pvc, pvc.version.product, pvc.version, None, True))
    for ent in entitlements:
        for pvc in by_version.get(ent.product_version_id, ()):
            sources.setdefault(pvc.capability.code, []).append(
                (pvc, ent.product_version.product, ent.product_version, ent, False))
    return sources


def _applies(code, entries, holder_type) -> bool:
    """Capacité active, et réservée aux organisations le cas échéant (membres d'équipe)."""
    return entries[0][0].capability.is_active and not (
        code in ORGANIZATION_ONLY and holder_type != CONTEXT_ORGANIZATION)


def _usage(code, holder_type, holder_id):
    if code == CAP_PUB_LISTING:
        return marketplace_services.count_active_offers(holder_type, holder_id)
    if code == CAP_TEAM_MEMBER and holder_type == CONTEXT_ORGANIZATION:
        return identity_services.count_active_members(holder_id)
    return None


def quotas_enforced() -> bool:
    """Interrupteur global des quotas (règle 11) : vrai par défaut."""
    return EntitlementsSettings.get_solo().enforce_quotas


def _enforcement_switch_without_creating() -> bool:
    """Interrupteur lu SANS créer la ligne (contrôles Django) : ligne absente = vrai, défaut du modèle."""
    value = EntitlementsSettings.objects.filter(pk=EntitlementsSettings.SINGLETON_ID).values_list(
        'enforce_quotas', flat=True).first()
    return True if value is None else bool(value)


def _compute_upgrade_ranks(holder_type) -> dict:
    """Meilleur rang offert, par capacité active, par les plans vendables à ce type de titulaire (version publiée la
    plus récente de chaque produit, au moins un prix). Trois requêtes quel que soit le nombre de plans."""
    versions = ProductVersion.objects.filter(
        status=ProductVersion.STATUS_PUBLISHED, product__is_active=True, product__is_free=False,
    ).select_related('product').prefetch_related(
        'prices', Prefetch('capabilities', queryset=ProductVersionCapability.objects.select_related('capability')),
    ).order_by('product_id', '-version')
    best, seen = {}, set()
    for version in versions:
        if version.product_id in seen:
            continue
        seen.add(version.product_id)  # la plus récente d'abord : même choix que `published_version`
        if not version.prices.all() or not _sale_open(version.product, version, holder_type):
            continue
        for pvc in version.capabilities.all():
            if pvc.capability.is_active:
                code = pvc.capability.code
                best[code] = max(best.get(code, (0, 0)), _rank((pvc,)))
    return best


def _upgrade_ranks(holder_type) -> dict:
    """`_compute_upgrade_ranks` mis en cache 60 s (cache local du processus), comme la liste publique des plans : un
    changement du catalogue se voit au plus tard une minute après."""
    key = f'payments:upgrade-ranks:{conf.environment()}:{holder_type}'
    ranks = cache.get(key)
    if ranks is None:
        ranks = _compute_upgrade_ranks(holder_type)
        cache.set(key, ranks, UPGRADE_RANKS_CACHE_SECONDS)
    return ranks


# --- Crédits de promotion (mode FLOW, ECA-03 Q4) -----------------------------------------------------------------

@dataclass(frozen=True)
class CreditLot:
    """Crédits d'UN droit effectif. Un crédit est un nombre de promotions, jamais une monnaie : ni transférable ni
    remboursable, il expire avec son droit (règle 9, ADR 0009 D4)."""
    entitlement: Entitlement
    line: ProductVersionCapability
    granted: Optional[int]  # None : illimité
    used: int

    @property
    def available(self) -> Optional[int]:
        return None if self.granted is None else max(self.granted - self.used, 0)


@dataclass(frozen=True)
class CreditAllowance:
    """Crédits d'un titulaire : les lots de ses droits effectifs, l'échéance la plus proche d'abord. Rien n'est
    stocké : tout se recalcule depuis les droits et les usages."""
    lots: tuple

    @property
    def unlimited(self) -> bool:
        return any(lot.granted is None for lot in self.lots)

    @property
    def granted(self) -> Optional[int]:
        return None if self.unlimited else sum(lot.granted for lot in self.lots)

    @property
    def used(self) -> int:
        return sum(lot.used for lot in self.lots)

    @property
    def remaining(self) -> Optional[int]:
        return None if self.unlimited else max(self.granted - self.used, 0)

    @property
    def carrier(self) -> Optional[CreditLot]:
        """Lot qui porte le prochain crédit (son échéance est celle qu'on annonce) ; à défaut le premier."""
        return next((lot for lot in self.lots if lot.available != 0), self.lots[0] if self.lots else None)

    def split(self, cost) -> Optional[list]:
        """Répartition de `cost` crédits sur les droits, celui qui expire le plus tôt d'abord : `[(lot, nombre), …]`,
        ou `None` si la SOMME des restes ne suffit pas (rien n'est alors imputé)."""
        shares, missing = [], cost
        for lot in self.lots:
            take = missing if lot.available is None else min(lot.available, missing)
            if take > 0:
                shares.append((lot, take))
                missing -= take
            if missing == 0:
                return shares
        return None


def credit_allowance(holder_type, holder_id, now=None, *, with_usage=True) -> CreditAllowance:
    """SOURCE UNIQUE des crédits disponibles (récapitulatif et consommation). Seuls les droits EFFECTIFS comptent : un
    droit échu, suspendu (remboursement total) ou à venir (renouvellement) ne donne rien. Le socle gratuit ne donne
    aucun crédit : il n'a pas de période à laquelle les rattacher. Échec FERMÉ, à l'inverse des quotas de stock : une
    ligne mal saisie ne donne aucun crédit (elle offrirait sinon des promotions gratuites). Pour consommer, appeler
    SOUS `HolderLock`."""
    entitlements = _effective_entitlements(holder_type, holder_id, now)
    if not entitlements:
        return CreditAllowance(())
    lines = {pvc.version_id: pvc for pvc in ProductVersionCapability.objects.filter(
        version_id__in={ent.product_version_id for ent in entitlements}, capability__code=CAP_PROMO_CREDIT,
        capability__is_active=True,
    ).select_related('capability')}
    used = {}
    if with_usage and lines:
        used = dict(PromotionCreditUse.objects.filter(
            entitlement_id__in=[ent.pk for ent in entitlements], released_at__isnull=True,
        ).values_list('entitlement_id').annotate(total=Sum('amount')))
    lots = []
    for ent in sorted(entitlements, key=lambda e: (e.expires_at, e.created_at, str(e.pk))):
        line = lines.get(ent.product_version_id)
        if line is None:
            continue
        if line.unlimited:
            granted = None
        elif line.limit_int is None:
            _report_configuration_error_once(
                'malformed', CAP_PROMO_CREDIT,
                "Crédits de promotion mal configurés : une version sans limite ni « illimité » ne donne aucun crédit "
                "(voir payments.W001).")
            continue
        elif line.limit_int <= 0:
            continue
        else:
            granted = line.limit_int
        lots.append(CreditLot(entitlement=ent, line=line, granted=granted, used=used.get(ent.pk, 0)))
    return CreditAllowance(tuple(lots))


def credit_denied(holder_type, holder_id, allowance) -> quotas.EntitlementDenied:
    """Refus « crédit insuffisant » : même corps que les autres quotas (`limit` = crédits donnés, `used` = crédits
    utilisés). L'interrupteur `enforce_quotas` ne s'y applique PAS : le désactiver offrirait des promotions sans
    paiement ni crédit à tous."""
    limit = quotas.Limit(limit=allowance.granted, unlimited=allowance.unlimited)
    return quotas.EntitlementDenied(
        CAP_PROMO_CREDIT, limit=allowance.granted, used=allowance.used,
        upgrade_available=_upgrade_on_denial(holder_type, holder_id, CAP_PROMO_CREDIT, limit))


def get_effective_limits(holder_type, holder_id, now=None, *, codes=None, with_usage=True, with_upgrade=False) -> dict:
    """Pour chaque capacité active : limite effective = max(socle gratuit, droits effectifs). `used` n'est renseigné
    que lorsqu'un module propriétaire expose l'occupation réelle (offres actives, membres d'équipe).
    `codes` restreint le calcul à ces capacités ; `with_usage=False` évite toute requête d'occupation ;
    `with_upgrade=True` calcule `upgrade_available` (catalogue vendable en cache 60 s), sinon il vaut `None`.
    `enforced` n'est vrai que pour une capacité de type compte, interrupteur des quotas actif, dont la limite est
    correctement saisie. La limite vient de `_decide`, comme celle du résolveur de la passerelle : le récapitulatif ne
    peut pas annoncer une limite que la passerelle n'applique pas (une ligne mal saisie décisive donne `limit` nul,
    `unlimited` faux, `enforced` faux, comme une ligne absente : échec ouvert, ADR 0012 D1).
    Exception, les crédits de promotion (mode FLOW) : `limit` est la SOMME des crédits des droits effectifs (jamais le
    maximum ni le socle gratuit), `used` les crédits pris sur ces droits, `resets_at` l'échéance du lot porteur, et
    `enforced` reste vrai même interrupteur coupé (voir `credit_denied`)."""
    enforced = quotas_enforced()
    upgrade_ranks = _upgrade_ranks(holder_type) if with_upgrade else None
    limits = {}
    for code, entries in _limit_sources(holder_type, holder_id, now, codes).items():
        decision = _decide(code, entries, holder_type)
        if decision is None:
            continue
        entry, limit, unlimited = decision.entry, decision.limit, decision.unlimited
        misconfigured, applied, resets_at = decision.misconfigured, enforced, None
        if code == CAP_PROMO_CREDIT:
            allowance = credit_allowance(holder_type, holder_id, now, with_usage=with_usage)
            used = allowance.used if with_usage else None
            limit, unlimited, misconfigured, applied = allowance.granted, allowance.unlimited, False, True
            lot = allowance.carrier
            if lot is not None:
                version = lot.entitlement.product_version
                entry = (lot.line, version.product, version, lot.entitlement, False)
                resets_at = lot.entitlement.expires_at
        else:
            used = _usage(code, holder_type, holder_id) if with_usage else None
        pvc, product, version, ent, is_free = entry
        limits[code] = {
            'code': code, 'label': pvc.capability.label, 'limit_type': pvc.capability.limit_type, 'limit': limit,
            'unlimited': unlimited, 'level': pvc.level_code or None, 'used': used,
            'remaining': (max(limit - used, 0) if limit is not None and used is not None else None),
            'over_limit': bool(limit is not None and used is not None and used > limit),
            'ui_state': 'FREE' if is_free else 'INCLUDED',
            'provisional': pvc.is_provisional,
            # Limite indéterminée (ligne mal saisie) : rien à dépasser, donc rien à proposer.
            'upgrade_available': (
                None if upgrade_ranks is None
                else not misconfigured and upgrade_ranks.get(code, (0, 0)) > (
                    _rank(entry) if code != CAP_PROMO_CREDIT else (2, 0) if unlimited else (1, limit))),
            'enforced': applied and pvc.capability.limit_type == Capability.LIMIT_COUNT and not misconfigured,
            'resets_at': resets_at,
            'source': {'product_code': product.code, 'product_name': version.name, 'version': version.version,
                       'expires_at': ent.expires_at if ent else None},
        }
        if limit is not None and used is not None and used >= limit:
            limits[code]['ui_state'] = 'LIMIT_REACHED'
    return limits


def _rank(entry):
    """Rang d'une ligne de limite, selon le TYPE de la capacité : niveau pour `LEVEL`, nombre sinon ; illimité en
    tête. Une ligne `COUNT` ne porte jamais de `level_code` (refusé par `ProductVersionCapability.clean`)."""
    pvc = entry[0]
    if pvc.unlimited:
        return (2, 0)
    if pvc.capability.limit_type == Capability.LIMIT_LEVEL:
        return (1, LEVEL_ORDER.index(pvc.level_code) if pvc.level_code in LEVEL_ORDER else -1)
    return (1, pvc.limit_int or 0)


def summary(ctx, *, full):
    """Récapitulatif d'un contexte. Sans `billing.view` (`full=False`, portée limitée) : limites, usage et
    `upgrade_available` seulement ; jamais de prix, de produit, de paiement ni d'échéance (`source` absent,
    `resets_at` nul, `current_entitlements` absent)."""
    limits = get_effective_limits(ctx.type, ctx.id, with_upgrade=True)
    capabilities = []
    for item in limits.values():
        entry = {k: v for k, v in item.items() if k != 'source'}
        if full:
            entry['source'] = item['source']
        else:
            entry['resets_at'] = None  # l'échéance d'un droit est une donnée de facturation
        capabilities.append(entry)
    body = {'holder': {'type': ctx.type, 'id': str(ctx.id)}, 'scope': 'full' if full else 'limited',
            'capabilities': sorted(capabilities, key=lambda c: c['code'])}
    if full:
        body['current_entitlements'] = [
            {'id': str(e.id), 'product_code': e.product_version.product.code, 'status': e.status,
             'starts_at': e.starts_at, 'expires_at': e.expires_at}
            for e in _effective_entitlements(ctx.type, ctx.id)
        ]
    return body


def _is_malformed(pvc) -> bool:
    """Ligne de type compte sans limite ni « illimité » (refusée par `ProductVersionCapability.clean`)."""
    return pvc.capability.limit_type == Capability.LIMIT_COUNT and not pvc.unlimited and pvc.limit_int is None


@dataclass(frozen=True)
class _Decision:
    """Limite effective d'une capacité pour un titulaire : SOURCE UNIQUE du récapitulatif (`get_effective_limits`) et
    du résolveur de la passerelle (`_resolve_limit`), qui ne peuvent donc plus diverger.

    `entry` : ligne `(ligne, produit, version, droit | None, socle ?)` que décrit le récapitulatif (libellé, niveau,
    `provisional`, `source`, `ui_state`). `misconfigured` : la limite décisive est mal saisie ; elle est traitée comme
    une ligne absente (échec ouvert, ADR 0012 D1) : `limit` nul, `unlimited` faux, jamais appliquée."""
    entry: tuple
    limit: Optional[int]
    unlimited: bool
    misconfigured: bool = False


def _decide(code, entries, holder_type) -> Optional[_Decision]:
    """Limite effective d'après les lignes du socle gratuit et des droits effectifs (`_limit_sources`), ou `None` si la
    capacité ne s'applique pas à ce titulaire (inactive, ou réservée aux organisations).

    - Une ligne valide « illimité » l'emporte toujours, même à côté d'une ligne mal saisie : rien n'est appliqué.
    - Sinon, une ligne mal saisie d'un droit PAYÉ rend la limite indéterminée (`misconfigured`) : elle ne ramène
      jamais son titulaire au socle gratuit ni à un autre plan moins généreux.
    - Une ligne mal saisie du socle gratuit est ignorée, comme si elle n'existait pas : une ligne valide d'un droit
      payé s'applique ; sans autre ligne valide, la limite est indéterminée (`misconfigured`).
    - Sinon, la meilleure ligne (`_rank` : illimité, puis le plus grand nombre ou le plus haut niveau ; à rang égal, le
      socle). Le contrôle `payments.W001` signale toute ligne mal saisie."""
    if not _applies(code, entries, holder_type):
        return None
    malformed = [entry for entry in entries if _is_malformed(entry[0])]
    paid_malformed = [entry for entry in malformed if entry[3] is not None]
    valid = [entry for entry in entries if not _is_malformed(entry[0])]
    unlimited = [entry for entry in valid if entry[0].unlimited]
    if unlimited:
        return _Decision(unlimited[0], limit=None, unlimited=True)
    if paid_malformed or not valid:
        return _Decision((paid_malformed or malformed)[0], limit=None, unlimited=False, misconfigured=True)
    best = max(valid, key=_rank)
    pvc = best[0]
    return _Decision(best, limit=None if pvc.unlimited else pvc.limit_int, unlimited=pvc.unlimited)


_REPORTED_CONFIGURATION_ERRORS = set()  # (cas, capacité) déjà journalisés par ce processus


def _report_configuration_error_once(kind, capability, message, *args):
    """Journalise une seule fois par processus et par (cas, capacité) : une configuration incomplète ne doit pas
    remplir le journal à chaque requête (le contrôle `payments.W001` la signale aussi au déploiement)."""
    key = (kind, capability)
    if key in _REPORTED_CONFIGURATION_ERRORS:
        return
    _REPORTED_CONFIGURATION_ERRORS.add(key)
    logger.error(message, *args)


def _resolve_limit(holder_type, holder_id, capability):
    """Résolveur enregistré auprès de `platform_core.quotas` : limite effective d'une capacité de type compte, ou
    `None` (laisser passer) si les quotas sont désactivés ou si aucune ligne n'existe. `None` aussi pour les crédits
    de promotion : mode FLOW, appliqués par `payments` lui-même (ECA-03 Q4), jamais par la passerelle.
    La limite vient de `_decide`, comme celle du récapitulatif ; une limite mal saisie donne `Limit(limit=None)` (la
    passerelle laisse passer, contrat point 5). Trois requêtes au plus (interrupteur, droits, lignes) ; ni catalogue
    vendable ni occupation."""
    if capability == CAP_PROMO_CREDIT or (capability in ORGANIZATION_ONLY and holder_type != CONTEXT_ORGANIZATION):
        return None
    if not quotas_enforced():
        return None
    entries = _limit_sources(holder_type, holder_id, codes={capability}).get(capability)
    if not entries:
        _report_configuration_error_once(
            'missing', capability,
            "Quota %s non appliqué : aucune ligne de limite (socle gratuit absent ou incomplet, voir payments.W001).",
            capability)
        return None
    decision = _decide(capability, entries, holder_type)
    if decision is None or entries[0][0].capability.limit_type != Capability.LIMIT_COUNT:
        return None
    malformed = [entry for entry in entries if _is_malformed(entry[0])]
    if malformed:
        _pvc, product, version, _ent, _is_free = malformed[0]
        _report_configuration_error_once(
            'malformed', capability,
            "Quota %s mal configuré : version %s de %s sans limite ni « illimité » (voir payments.W001).",
            capability, version.version, product.code)
    return quotas.Limit(
        limit=decision.limit, unlimited=decision.unlimited, provisional=decision.entry[0].is_provisional)


def _upgrade_on_denial(holder_type, holder_id, capability, limit) -> bool:
    """Second crochet de la passerelle, appelé seulement au refus : un plan vendable à ce type de titulaire offre-t-il
    une limite supérieure ou illimitée ? Même comparaison que le récapitulatif (rang d'une ligne de type compte)."""
    current = (2, 0) if limit.unlimited else (1, limit.limit or 0)
    return _upgrade_ranks(holder_type).get(capability, (0, 0)) > current


def register_quota_resolver():
    quotas.register_limit_resolver(_resolve_limit, upgrade=_upgrade_on_denial)


# --- Contrôles de configuration (contrôles Django `payments.W001` et `payments.W002`) --------------------------------

def _applicable_lines_scope():
    """Lignes qui s'appliquent ou peuvent s'appliquer : socle gratuit (appliqué à tous, même marqué `is_demo`),
    versions publiées des plans payants actifs hors démonstration, versions (même retirées) portées par un droit
    ACTIF hors démonstration. Les plans de démonstration ne sont jamais vendus en production."""
    held = Entitlement.objects.filter(status=Entitlement.ACTIVE).values('product_version_id')
    return (
        Q(version_id=_free_version_id())
        | Q(version__status=ProductVersion.STATUS_PUBLISHED, version__product__is_active=True,
            version__product__is_free=False, version__product__is_demo=False)
        | Q(version_id__in=held, version__product__is_demo=False)
    )


def provisional_enforced_limits() -> list:
    """Codes des capacités de type compte appliquées dont une limite est encore provisoire (`payments.W002`). Vide si
    l'interrupteur est coupé ; il est lu sans créer la ligne."""
    if not _enforcement_switch_without_creating():
        return []
    return sorted(set(ProductVersionCapability.objects.filter(
        _applicable_lines_scope(), is_provisional=True, capability__is_active=True,
        capability__limit_type=Capability.LIMIT_COUNT,
    ).values_list('capability__code', flat=True)))


def quota_configuration_problems() -> list:
    """Configurations qui OUVRENT un quota sans bruit (`payments.W001`, ADR 0012 D1) : aucun socle gratuit publié,
    plusieurs produits gratuits actifs, ligne active de type compte absente du socle pour un quota appliqué par la
    passerelle, ligne de type compte applicable (même portée que `payments.W002`) sans limite ni « illimité ».
    Vide si l'interrupteur est coupé (aucun quota appliqué) ; il est lu sans créer la ligne."""
    if not _enforcement_switch_without_creating():
        return []
    problems = []
    free_version = _free_versions().select_related('product').first()
    if free_version is None:
        problems.append("aucun produit gratuit actif n'a de version publiée (socle des quotas absent)")
    else:
        free_codes = sorted(set(_free_versions().values_list('product__code', flat=True)))
        if len(free_codes) > 1:
            problems.append(
                f"plusieurs produits gratuits actifs ({', '.join(free_codes)}) : seul "
                f"{free_version.product.code} sert de socle (ordre du back-office)")
        present = set(ProductVersionCapability.objects.filter(
            version=free_version, capability__is_active=True, capability__limit_type=Capability.LIMIT_COUNT,
        ).values_list('capability__code', flat=True))
        problems.extend(
            f"{code} absent du socle gratuit ({free_version.product.code} v{free_version.version})"
            for code in BASELINE_COUNT_CAPABILITIES if code not in present)
    malformed = ProductVersionCapability.objects.filter(
        _applicable_lines_scope(), capability__is_active=True, capability__limit_type=Capability.LIMIT_COUNT,
        limit_int__isnull=True, unlimited=False,
    ).order_by('capability__code', 'version__product__code', 'version__version').values_list(
        'capability__code', 'version__product__code', 'version__version')
    problems.extend(
        f"{code} sans limite ni « illimité » ({product} v{version})" for code, product, version in malformed)
    return problems


# --- Achat -----------------------------------------------------------------------------------------------------------

def holder_lock(holder_type, holder_id):
    """Identifiant du verrou du titulaire, créé au besoin AVANT la transaction qui écrit.

    Pas de `transaction.atomic()` autour (PAY-LOCK) : `get_or_create` lit en autocommit puis insère dans sa propre
    transaction, dont l'insertion est la première instruction (SQLite attend alors le verrou d'écriture au lieu de
    répondre « database is locked », ce qu'il fait quand une transaction différée qui a déjà lu veut écrire). Deux
    premières opérations simultanées se rejoignent sur la contrainte d'unicité : `get_or_create` intercepte
    l'`IntegrityError` et relit la ligne gagnante."""
    lock, _ = HolderLock.objects.get_or_create(holder_type=holder_type, holder_id=holder_id)
    return lock.pk


def _history(entitlement, from_status, to_status, reason, source_ref=None):
    try:
        with transaction.atomic():
            EntitlementHistory.objects.create(
                entitlement=entitlement, from_status=from_status, to_status=to_status, reason=reason, source_ref=source_ref,
            )
    except IntegrityError:
        pass  # transition déjà enregistrée pour cette source : rejeu sans effet


def _audit(action, purchase, details='', actor=None):
    record_audit(actor, action, target=purchase, details=details, context=(purchase.holder_type, purchase.holder_id))


def create_purchase(*, user, ctx, product_code, currency, method, msisdn, idempotency_key):
    """Achat d'un plan pour le contexte actif. Renvoie `(purchase, created)`. Aucun montant du client : le prix vient
    de la base. T1 (droit PENDING, sous verrou du titulaire) puis T2 (paiement), sans transaction commune."""
    ensure_billing(ctx, 'purchase')

    def replay(existing):
        """Même clé : mêmes paramètres exigés ; retransmet au besoin, sans jamais créer un second paiement."""
        if (existing.product_code, existing.currency, existing.holder_type, existing.holder_id) != (
                product_code, currency, ctx.type, ctx.id):
            raise payment_services.IdempotencyConflict()
        if existing.status == Purchase.OPEN and (
                existing.payment_id is None or payment_services.needs_submission(existing.payment_id)):
            _pay(existing, user, method, msisdn)
        existing.refresh_from_db()
        return existing, False

    existing = Purchase.objects.filter(buyer_id=user.pk, idempotency_key=idempotency_key).first()
    if existing is not None:
        return replay(existing)
    product = Product.objects.filter(code=product_code).first()
    if product is None:
        raise CodedAPIException("Plan introuvable.", 'product_not_found', 404)
    version = published_version(product)
    if not is_purchasable(product, version, currency):
        raise CodedAPIException("Ce plan n'est pas encore en vente.", 'product_not_purchasable', 409)
    if ctx.type not in (version.eligible_holder_types or []):
        raise CodedAPIException("Ce plan n'est pas ouvert à ce type de compte.", 'holder_not_eligible', 409)
    payment_services.precheck_payment(purpose_type=states.PURPOSE_PLAN, currency=currency, method=method)

    lock_id = holder_lock(ctx.type, ctx.id)
    with transaction.atomic():
        lock_row(HolderLock, lock_id)
        existing = Purchase.objects.filter(buyer_id=user.pk, idempotency_key=idempotency_key).first()
        if existing is None:
            open_purchase = Purchase.objects.filter(
                holder_type=ctx.type, holder_id=ctx.id, product_code=product.code, status=Purchase.OPEN).first()
            if open_purchase is not None:
                raise CodedAPIException(
                    "Un achat est déjà en cours pour ce plan.", 'purchase_already_open', 409,
                    extra={'purchase_id': str(open_purchase.id)})
            purchase = Purchase.objects.create(
                holder_type=ctx.type, holder_id=ctx.id, buyer_id=user.pk, product_version=version,
                product_code=product.code, currency=currency, price_paid=version.prices.get(currency=currency).amount,
                idempotency_key=idempotency_key,
            )
            entitlement = Entitlement.objects.create(
                holder_type=ctx.type, holder_id=ctx.id, product_version=version, purchase=purchase)
            _history(entitlement, '', Entitlement.PENDING, 'purchase_created')
            _audit('PURCHASE_CREATED', purchase, f'product={product.code}; currency={currency}', actor=user)
    if existing is not None:
        return replay(existing)
    _pay(purchase, user, method, msisdn)
    purchase.refresh_from_db()
    return purchase, True


def _pay(purchase, user, method, msisdn):
    result = payment_services.create_payment(
        idempotency_key=f'purchase:{purchase.id}', payer_user_id=user.pk, payer_context_type=purchase.holder_type,
        payer_context_id=purchase.holder_id, purpose_type=states.PURPOSE_PLAN, purpose_id=purchase.id,
        item_amount=purchase.price_paid, currency=purchase.currency, method=method, msisdn=msisdn,
    )
    Purchase.objects.filter(pk=purchase.pk, payment_id__isnull=True).update(payment_id=result.payment_id)


def cancel_purchase(purchase_id, user):
    """Annule un achat dont le paiement n'a jamais été soumis (INITIATED, sans référence fournisseur)."""
    purchase = Purchase.objects.get(pk=purchase_id)
    if purchase.status != Purchase.OPEN:
        raise CodedAPIException("Cet achat ne peut plus être annulé.", 'payment_not_cancellable', 409)
    if purchase.payment_id:
        payment_services.cancel_payment(purchase.payment_id, user.pk)  # 409 si déjà transmis ou final
    lock_id = holder_lock(purchase.holder_type, purchase.holder_id)
    with transaction.atomic():
        lock_row(HolderLock, lock_id)
        if Purchase.objects.filter(pk=purchase.pk, status=Purchase.OPEN).update(
                status=Purchase.CLOSED, close_reason='cancelled') == 0:
            # Avec la diffusion immédiate de l'outbox, l'abonné `on_payment_closed` a pu clore l'achat entre-temps.
            current = Purchase.objects.get(pk=purchase.pk)
            if not (current.status == Purchase.CLOSED and current.close_reason in ('cancelled', 'payment_closed')):
                raise CodedAPIException("Cet achat ne peut plus être annulé.", 'payment_not_cancellable', 409)
            return current
        for ent in Entitlement.objects.filter(purchase=purchase, status=Entitlement.PENDING):
            Entitlement.objects.filter(pk=ent.pk, status=Entitlement.PENDING).update(
                status=Entitlement.REVOKED, status_reason='cancelled')
            _history(ent, Entitlement.PENDING, Entitlement.REVOKED, 'cancelled')
        _audit('PURCHASE_CANCELLED', purchase, actor=user)
    purchase.refresh_from_db()
    return purchase


# --- Abonnés aux événements de paiement (idempotents, filtrent `purpose_type`) -------------------------------------

def _load_purchase(payload):
    from apps.common.utils import parse_uuid

    purchase_id = parse_uuid(payload.get('purpose_id'))
    purchase = Purchase.objects.filter(pk=purchase_id).first() if purchase_id else None
    if purchase is None:
        raise PermanentEventError("achat inconnu")
    return purchase


def _activate(purchase, transition_id, *, reopen=False):
    """À appeler sous le verrou du titulaire. Démarre à la fin du droit effectif du même produit (renouvellement sans
    trou ni chevauchement), sinon tout de suite."""
    now = timezone.now()
    entitlement = Entitlement.objects.filter(purchase=purchase).order_by('created_at').first()
    version = purchase.product_version
    latest = Entitlement.objects.filter(
        holder_type=purchase.holder_type, holder_id=purchase.holder_id, status=Entitlement.ACTIVE,
        product_version__product_id=version.product_id, expires_at__gt=now,
    ).exclude(pk=entitlement.pk).order_by('-expires_at').first()
    starts = max(now, latest.expires_at) if latest else now
    expires = starts + timedelta(days=version.period_days or 0)
    from_status = entitlement.status
    Entitlement.objects.filter(pk=entitlement.pk).update(
        status=Entitlement.ACTIVE, status_reason='payment_succeeded', starts_at=starts, expires_at=expires)
    _history(entitlement, from_status, Entitlement.ACTIVE, 'payment_succeeded', transition_id)
    _audit('PAYMENT_LATE_CONFIRMATION_APPLIED' if reopen else 'ENTITLEMENT_ACTIVATED', purchase,
           f'product={purchase.product_code}')


def on_payment_succeeded(payload):
    if payload.get('purpose_type') != states.PURPOSE_PLAN:
        return
    from apps.common.utils import parse_uuid

    purchase = _load_purchase(payload)
    payment = payment_services.get_payment(parse_uuid(payload.get('payment_id')))
    if payment is None or payment.item_amount != purchase.price_paid or payment.currency != purchase.currency \
            or Decimal(str(payload.get('total_amount'))) != payment.total_amount:
        # Jamais d'activation sur un montant discordant : cas + remboursement à approuver (pas d'exception, qui
        # annulerait ces écritures avec la transaction de l'abonné).
        return payment_services.flag_unserved(payment)
    transition_id = parse_uuid(payload.get('transition_id'))
    lock_id = holder_lock(purchase.holder_type, purchase.holder_id)
    with transaction.atomic():
        lock_row(HolderLock, lock_id)
        purchase = Purchase.objects.get(pk=purchase.pk)
        if purchase.status == Purchase.COMPLETED:
            return  # événement rejoué : aucun second droit
        reopen = purchase.status == Purchase.CLOSED
        Purchase.objects.filter(pk=purchase.pk, status=purchase.status).update(
            status=Purchase.COMPLETED, close_reason='', paid_at=timezone.now(), payment_id=payment.id)
        purchase.refresh_from_db()
        # Confirmation livrée après le remboursement total (reprise tardive) : `on_refund_changed` n'a alors trouvé
        # aucun droit actif. Le droit ne doit ni devenir actif ni ouvrir de crédits.
        if payment_services.get_refund_summary(payment.id)['scope'] == 'total':
            _suspend_before_activation(purchase, transition_id)
        else:
            _activate(purchase, transition_id, reopen=reopen)


def _suspend_before_activation(purchase, transition_id):
    """À appeler sous le verrou du titulaire : le droit d'un achat déjà remboursé naît suspendu, sans période."""
    entitlement = Entitlement.objects.filter(purchase=purchase).order_by('created_at').first()
    from_status = entitlement.status
    Entitlement.objects.filter(pk=entitlement.pk).update(status=Entitlement.SUSPENDED, status_reason='refunded')
    _history(entitlement, from_status, Entitlement.SUSPENDED, 'refunded', transition_id)
    _audit('ENTITLEMENT_SUSPENDED', purchase, 'reason=refunded_before_activation')


def on_payment_closed(payload):
    if payload.get('purpose_type') != states.PURPOSE_PLAN:
        return
    purchase = _load_purchase(payload)
    lock_id = holder_lock(purchase.holder_type, purchase.holder_id)
    with transaction.atomic():
        lock_row(HolderLock, lock_id)
        if Purchase.objects.filter(pk=purchase.pk, status=Purchase.OPEN).update(
                status=Purchase.CLOSED, close_reason='payment_closed') == 0:
            return
        for ent in Entitlement.objects.filter(purchase=purchase, status=Entitlement.PENDING):
            Entitlement.objects.filter(pk=ent.pk, status=Entitlement.PENDING).update(
                status=Entitlement.REVOKED, status_reason='payment_closed')
            _history(ent, Entitlement.PENDING, Entitlement.REVOKED, 'payment_closed')
        _audit('PURCHASE_CLOSED', purchase, 'reason=payment_closed')


def on_refund_changed(payload):
    """Remboursement TOTAL confirmé : le droit est suspendu (politique par défaut). Un remboursement partiel n'ôte
    rien. L'état du paiement et celui du droit restent indépendants (règle 8)."""
    if payload.get('purpose_type') != states.PURPOSE_PLAN or payload.get('refund_status') != states.R_REFUNDED:
        return
    if not payload.get('is_full'):
        return
    from apps.common.utils import parse_uuid

    purchase = _load_purchase(payload)
    lock_id = holder_lock(purchase.holder_type, purchase.holder_id)
    with transaction.atomic():
        lock_row(HolderLock, lock_id)
        for ent in Entitlement.objects.filter(purchase=purchase, status=Entitlement.ACTIVE):
            Entitlement.objects.filter(pk=ent.pk, status=Entitlement.ACTIVE).update(
                status=Entitlement.SUSPENDED, status_reason='refunded')
            _history(ent, Entitlement.ACTIVE, Entitlement.SUSPENDED, 'refunded', parse_uuid(payload.get('transition_id')))
        _audit('ENTITLEMENT_SUSPENDED', purchase, 'reason=refunded')


# --- Échéances (commande cron) ---------------------------------------------------------------------------------------

def expire_entitlements(now=None) -> dict:
    now = now or timezone.now()
    expired = 0
    for ent in Entitlement.objects.filter(status=Entitlement.ACTIVE, expires_at__lte=now):
        if Entitlement.objects.filter(pk=ent.pk, status=Entitlement.ACTIVE).update(
                status=Entitlement.EXPIRED, status_reason='period_elapsed'):
            _history(ent, Entitlement.ACTIVE, Entitlement.EXPIRED, 'period_elapsed')
            expired += 1
    closed = 0
    cutoff = now - timedelta(minutes=ORPHAN_PURCHASE_MINUTES)
    for purchase in Purchase.objects.filter(status=Purchase.OPEN, payment_id__isnull=True, created_at__lte=cutoff):
        payment = payment_services.find_payment_for_purpose(states.PURPOSE_PLAN, purchase.id)
        if payment is not None:  # coupure entre le paiement et son rattachement : on rattache, on ne clôt pas
            Purchase.objects.filter(pk=purchase.pk, payment_id__isnull=True).update(payment_id=payment.id)
            continue
        lock_id = holder_lock(purchase.holder_type, purchase.holder_id)
        with transaction.atomic():
            lock_row(HolderLock, lock_id)
            if Purchase.objects.filter(pk=purchase.pk, status=Purchase.OPEN, payment_id__isnull=True).update(
                    status=Purchase.CLOSED, close_reason='no_payment'):
                for ent in Entitlement.objects.filter(purchase=purchase, status=Entitlement.PENDING):
                    Entitlement.objects.filter(pk=ent.pk).update(status=Entitlement.REVOKED, status_reason='no_payment')
                    _history(ent, Entitlement.PENDING, Entitlement.REVOKED, 'no_payment')
                closed += 1
    return {'expired': expired, 'orphans_closed': closed}
