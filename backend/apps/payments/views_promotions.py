"""Vues des promotions « Sponsorisé » (`/api/v1/promotions/`)."""
from rest_framework import permissions
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.exception_handler import CodedAPIException
from apps.common.pagination import StandardPagination
from apps.common.throttles import PublicIpThrottle, normalize_ip
from apps.common.utils import parse_uuid
from apps.events import services as events_services
from apps.identity import services as identity_services
from apps.visibility import services as visibility_services

from . import plans_services, promotion_targets, promotions_services, services as payment_services
from .api_helpers import (
    PurchaseThrottle, idempotency_key, ok, paginated, payment_input, reject_amount, replayed,
)
from .models import Promotion
from .serializers import payment_dict


def promotion_dict(promotion):
    payment = payment_services.get_payment(promotion.payment_id) if promotion.payment_id else None
    return {
        'id': str(promotion.id), 'status': promotion.status, 'status_reason': promotion.status_reason,
        'target': {'type': promotion.target_type, 'id': str(promotion.target_id)},
        'package': {'code': promotion.package_code, 'name': promotion.package.name,
                    'duration_days': promotion.duration_days},
        'currency': promotion.currency, 'price_paid': str(promotion.price_paid), 'funding': promotion.funding,
        'city_id': str(promotion.city_id) if promotion.city_id else None,
        'commune_id': str(promotion.commune_id) if promotion.commune_id else None,
        'category_id': str(promotion.category_id) if promotion.category_id else None,
        'starts_at': promotion.starts_at, 'ends_at': promotion.ends_at, 'created_at': promotion.created_at,
        'payment': payment_dict(payment) if payment else None,
    }


def _promotions_with_titles(promotions):
    """Page de « Mes promotions » : `target.title` en plus pour un événement, un emploi ou une campagne (`null` si la cible
    a disparu)."""
    titles = promotions_services.get_target_titles(promotions)
    rows = [promotion_dict(promotion) for promotion in promotions]
    for promotion, row in zip(promotions, rows):
        if promotion.target_type in promotion_targets.KINDS:
            row['target']['title'] = titles.get((promotion.target_type, promotion.target_id))
    return rows


def _optional_uuid(data, field):
    raw = data.get(field)
    if raw in (None, ''):
        return None
    parsed = parse_uuid(raw)
    if parsed is None:
        raise CodedAPIException({field: ["Identifiant invalide."]}, 'invalid', 400)
    return parsed


def _sponsored_category(surface, raw):
    """Catégorie consultée, dans le référentiel de la surface ; `None` si absente ou illisible."""
    if not raw:
        return None
    if surface != promotion_targets.SURFACE_EVENTS:
        return parse_uuid(raw)
    try:
        return events_services.resolve_category(raw)
    except CodedAPIException:
        return None


class TargetView(identity_services.ActingContextMixin, APIView):
    """`GET /promotions/targets/<type>/<uuid>/` : la cible vue par l'écran d'achat (mêmes droits que l'achat)."""

    def get(self, request, kind, pk):
        target_type = kind.upper()
        info = promotions_services.get_target(request.user, self.acting_context, target_type, pk)
        return ok({
            'type': target_type, 'id': str(info.id), 'title': info.title,
            'city_id': str(info.city_id) if info.city_id else None,
            'commune_id': str(info.commune_id) if info.commune_id else None,
            'date': info.date, 'promotable': info.is_promotable, 'allows_category': False,
        })


class PackageListView(APIView):
    """`GET /promotions/packages/` : formules et prix lus en base (public, mis en cache 60 s)."""

    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request):
        paginator = StandardPagination()
        page = paginator.paginate_queryset(promotions_services.list_packages(), request, view=self)
        response = paginator.get_paginated_response(page)
        response['Cache-Control'] = 'public, max-age=60'
        return response


class SponsoredView(APIView):
    """`GET /promotions/sponsored/?surface=&city=&commune=&category=&limit=&exclude=` : emplacements sponsorisés, SÉPARÉS
    du classement organique et toujours libellés « Sponsorisé ». Public. Ne renvoie jamais un résultat organique.
    `surface` : `marketplace` (défaut ; `category` = UUID), `events` (`category` = identifiant de lien ou UUID), `jobs`
    ou `campaigns` (`category` ignoré : ni les offres d'emploi ni les campagnes n'en ont)."""

    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request):
        params = request.query_params
        try:
            limit = max(1, min(int(params.get('limit', 10)), 20))
        except ValueError:
            limit = 10
        exclude = [x for x in params.get('exclude', '').split(',') if x][:100]
        city_id = parse_uuid(params.get('city')) if params.get('city') else None
        surface = params.get('surface') or promotion_targets.SURFACE_MARKETPLACE
        without_category = (promotion_targets.SURFACE_JOBS, promotion_targets.SURFACE_CAMPAIGNS)
        raw_category = None if surface in without_category else params.get('category')
        category_id = _sponsored_category(surface, raw_category)
        commune_id = parse_uuid(params.get('commune')) if params.get('commune') else None
        # Un filtre illisible ne s'élargit jamais en « tout » : aucun emplacement.
        invalid = (params.get('city') and city_id is None) or (raw_category and category_id is None) \
            or (params.get('commune') and commune_id is None)
        slots = [] if invalid else promotions_services.sponsored_slots(
            city_id=city_id, category_id=category_id, commune_id=commune_id, limit=limit, exclude_ids=exclude,
            surface=surface)
        for slot in slots:
            # Jeton à renvoyer à `sponsored/events/` pour compter l'affichage ou le clic (L1-14).
            slot['tracking_token'] = visibility_services.sponsored_token(slot['promotion_id'])
        cfg = promotions_services.get_settings()
        response = Response({'label': promotions_services.SPONSORED_LABEL, 'every_n': cfg.sponsored_every_n,
                             'results': slots})
        response['Cache-Control'] = 'no-store'
        return response


class SponsoredEventThrottle(PublicIpThrottle):
    scope = 'sponsored_event'
    rate = '600/hour'


class SponsoredEventView(APIView):
    """`POST /promotions/sponsored/events/` `{"type": "impression"|"click", "tokens": [...]}` : compte les affichages et
    clics des emplacements « Sponsorisé ». Public, sans cookie ni identifiant de visiteur. Répond toujours 204 pour un
    corps bien formé, compté ou non (aucun oracle)."""

    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_classes = [SponsoredEventThrottle]
    acting_context_exempt = "public : compteur anonyme d'affichages et de clics sponsorisés"
    MAX_TOKENS = 20

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        event, tokens = data.get('type'), data.get('tokens')
        errors = {}
        if event not in visibility_services.SPONSORED_EVENTS:
            errors['type'] = ["Valeur attendue : impression ou click."]
        if not isinstance(tokens, list) or not 1 <= len(tokens) <= self.MAX_TOKENS:
            errors['tokens'] = [f"Liste de 1 à {self.MAX_TOKENS} jetons attendue."]
        if errors:
            raise CodedAPIException(errors, 'invalid', 400)
        ident = normalize_ip(SponsoredEventThrottle().get_ident(request))
        # Une promotion citée deux fois dans le même envoi ne compte qu'une fois.
        promotion_ids = {visibility_services.read_sponsored_token(token) for token in tokens} - {None}
        for promotion_id in promotion_ids:
            if promotions_services.is_promotion_serving(promotion_id):
                visibility_services.record_sponsored_event(promotion_id, event, ident)
        return Response(status=204)


class PromotionListCreateView(identity_services.ActingContextMixin, APIView):
    """`GET|POST /promotions/` : promotions du contexte actif ; achat (`Idempotency-Key` obligatoire). `funding` :
    `PAYMENT` (défaut) ou `CREDIT` (crédit du plan : ni `payment` ni fournisseur, promotion active aussitôt)."""

    def get_throttles(self):
        throttles = super().get_throttles()
        if self.request.method == 'POST':
            throttles.append(PurchaseThrottle())
        return throttles

    def get(self, request):
        ctx = self.acting_context
        plans_services.ensure_billing(ctx, 'view')
        qs = Promotion.objects.filter(owner_context_type=ctx.type, owner_context_id=ctx.id).select_related('package')
        if request.query_params.get('status'):
            qs = qs.filter(status=request.query_params['status'])
        return paginated(self, qs.order_by('-created_at', 'id'), fn_page=_promotions_with_titles)

    def post(self, request):
        ctx = self.acting_context
        key = idempotency_key(request)
        data = request.data if isinstance(request.data, dict) else {}
        funding = data.get('funding')
        if funding is None:
            funding = Promotion.FUNDING_PAYMENT
        if funding not in Promotion.FUNDINGS:
            raise CodedAPIException({'funding': ["Mode de financement inconnu."]}, 'invalid', 400)
        if funding == Promotion.FUNDING_CREDIT:
            reject_amount(data)
            method, msisdn = None, ''  # aucun paiement : `payment` est ignoré
        else:
            method, msisdn = payment_input(data)
        errors = {}
        target_type, package_code, currency = data.get('target_type'), data.get('package_code'), data.get('currency')
        target_id = parse_uuid(data.get('target_id'))
        if target_type not in promotions_services.TARGET_TYPES:
            errors['target_type'] = ["Type de cible inconnu."]
        if target_id is None:
            errors['target_id'] = ["Identifiant invalide."]
        if not isinstance(package_code, str) or not package_code:
            errors['package_code'] = ["Ce champ est obligatoire."]
        if currency not in ('USD', 'CDF'):
            errors['currency'] = ["Devise non acceptée."]
        if errors:
            raise CodedAPIException(errors, 'invalid', 400)
        promotion, created = promotions_services.create_promotion(
            user=request.user, ctx=ctx, target_type=target_type, target_id=target_id, package_code=package_code,
            currency=currency, city_id=_optional_uuid(data, 'city_id'), category_id=_optional_uuid(data, 'category_id'),
            commune_id=_optional_uuid(data, 'commune_id'),
            method=method, msisdn=msisdn, idempotency_key=key, funding=funding,
        )
        return replayed(ok(promotion_dict(promotion), status=201 if created else 200), created)


class PromotionDetailView(identity_services.ActingContextMixin, APIView):
    """`GET /promotions/<uuid>/` : état d'une promotion (le front relit jusqu'à `ACTIVE`). 404 pour un tiers."""

    def get(self, request, pk):
        promotion = Promotion.objects.filter(pk=pk).select_related('package').first()
        if promotion is None:
            raise NotFound("Introuvable.")
        plans_services.ensure_billing_on(request.user, promotion.owner_context_type, promotion.owner_context_id, 'view')
        return ok(promotion_dict(promotion))


class _StaffPromotionView(APIView):
    acting_context_exempt = "personnel : modération des promotions, hors contexte (droit Django requis)"


class StaffPromotionListView(_StaffPromotionView):
    """`GET /promotions/staff/` : toutes les promotions (filtre `status`)."""

    def get(self, request):
        promotions_services._ensure_moderator(request.user)
        qs = Promotion.objects.select_related('package')
        if request.query_params.get('status'):
            qs = qs.filter(status=request.query_params['status'])
        return paginated(self, qs.order_by('-created_at', 'id'), promotion_dict)


class StaffPromotionSuspendView(_StaffPromotionView):
    """`POST /promotions/staff/<uuid>/suspend/` : `reason_code` (code court, sans donnée personnelle). Journalisé."""

    def post(self, request, pk):
        data = request.data if isinstance(request.data, dict) else {}
        promotion = promotions_services.suspend_promotion(pk, request.user, str(data.get('reason_code', 'staff')))
        return ok(promotion_dict(promotion))


class StaffPromotionReinstateView(_StaffPromotionView):
    """`POST /promotions/staff/<uuid>/reinstate/`. Journalisé."""

    def post(self, request, pk):
        return ok(promotion_dict(promotions_services.reinstate_promotion(pk, request.user)))
