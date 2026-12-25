"""Vues du suivi et de la page publique d'organisation (DEMO-A). Fines : tout le métier est dans `services.py`."""
from rest_framework import permissions, serializers, status, viewsets
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.contexts import CONTEXT_ORGANIZATION
from apps.common.image_uploads import validate_uploaded_image
from apps.common.pagination import StandardPagination
from apps.common.utils import parse_uuid
from apps.identity import services as identity_services
from apps.reviews import services as reviews_services

from . import services
from .models import Post

PUBLIC_CACHE_SECONDS = 60


def _media_url(request, path):
    return request.build_absolute_uri(path) if path else None


def _iso(value):
    return serializers.DateTimeField().to_representation(value) if value else None


def _private(response):
    response['Cache-Control'] = 'private, no-store'
    return response


def serialize_post(request, post):
    return {
        'id': str(post.pk), 'body': post.body, 'image': _media_url(request, post.image.url if post.image else None),
        'created_at': _iso(post.created_at),
    }


class PublicReadMixin:
    """Lecture publique sans authentification (un jeton périmé ne casse pas la page) ; les autres méthodes gardent
    l'authentification JWT du projet. Les permissions se décident par action (`list` publique)."""

    public_actions = ('list',)

    def initialize_request(self, request, *args, **kwargs):
        self._public_read = request.method in ('GET', 'HEAD', 'OPTIONS')
        return super().initialize_request(request, *args, **kwargs)

    def get_authenticators(self):
        return [] if getattr(self, '_public_read', False) else super().get_authenticators()

    def get_permissions(self):
        if getattr(self, 'action', None) in self.public_actions:
            return [permissions.AllowAny()]
        return [permissions.IsAuthenticated()]

    @staticmethod
    def cacheable(request, response):
        if not request.META.get('HTTP_X_CONTEXT') and not request.META.get('HTTP_AUTHORIZATION'):
            response['Cache-Control'] = f'public, max-age={PUBLIC_CACHE_SECONDS}'
        return response


# --- Page publique --------------------------------------------------------------------------------------------

class OrganizationPageView(APIView):
    """`GET pages/organizations/<uuid>/` : page publique (liste blanche stricte, règle 10)."""

    acting_context_exempt = "page publique en lecture seule, indépendante du demandeur"
    authentication_classes = []  # un jeton périmé ne casse pas la page publique
    permission_classes = [permissions.AllowAny]
    http_method_names = ['get', 'head', 'options']

    def get(self, request, pk):
        target = services.require_public_target(CONTEXT_ORGANIZATION, pk)
        summary, organization = target.summary, target.organization
        # Note du CONTEXTE seul (règle 4) ; sous le seuil d'affichage, le nombre d'avis n'est pas public non plus.
        rating = reviews_services.get_seller_ratings(CONTEXT_ORGANIZATION, [pk])[pk]
        if rating.average is None:
            rating = reviews_services.RatingSummary(None, 0)
        categories = identity_services.get_category_ids_by_organization([organization]).get(organization.pk, [])
        data = {
            'context_type': CONTEXT_ORGANIZATION,
            'context_id': str(summary.context_id),
            'display_name': summary.display_name,
            'photo': _media_url(request, summary.photo),
            'cover': None,  # aucun champ de couverture côté identité (point ouvert)
            'description': summary.description or '',
            'org_type': summary.org_type,
            'city_id': str(organization.city_id) if organization.city_id else None,
            'commune_id': str(organization.commune_id) if organization.commune_id else None,
            'category_ids': [str(category) for category in categories],
            'verified_claims': [
                {'code': c['code'], 'label': c['label'], 'verified_at': _iso(c['verified_at'])}
                for c in summary.verified_claims
            ],
            'verification_summary': summary.verification_summary,
            'member_since': _iso(summary.member_since),
            'followers_count': services.followers_count(CONTEXT_ORGANIZATION, pk),
            'active_offers_count': target.active_offers_count,
            'posts_count': services.posts_count(CONTEXT_ORGANIZATION, pk),
            'seller_rating': {'average': rating.average, 'count': rating.count},
        }
        return PublicReadMixin.cacheable(request, Response(data))


class PostBodySerializer(serializers.Serializer):
    body = serializers.CharField(trim_whitespace=True, allow_blank=False)
    image = serializers.ImageField(required=False, allow_null=True, validators=[validate_uploaded_image])

    def validate_body(self, value):
        limit = services.get_settings().post_max_length
        if len(value) > limit:
            raise serializers.ValidationError(f"Le texte ne doit pas dépasser {limit} caractères.")
        return value


class OrganizationPostsViewSet(PublicReadMixin, viewsets.ViewSet):
    """`list` (public, paginé) et `create` (`offer.edit`) de `pages/organizations/<uuid>/posts/`."""

    acting_context_exempt = "fil public en lecture ; publication autorisée d'après le rôle réel dans l'organisation du chemin"
    http_method_names = ['get', 'post', 'head', 'options']

    def list(self, request, pk):
        services.require_public_target(CONTEXT_ORGANIZATION, pk)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(services.public_posts(CONTEXT_ORGANIZATION, pk), request, view=self)
        response = paginator.get_paginated_response([serialize_post(request, post) for post in page])
        return self.cacheable(request, response)

    def create(self, request, pk):
        services.ensure_can_post(request.user, pk)  # avant `is_valid`, qui décode la photo
        body = PostBodySerializer(data=request.data)
        body.is_valid(raise_exception=True)
        post = services.create_post(
            request.user, pk, body=body.validated_data['body'], image=body.validated_data.get('image'),
        )
        return _private(Response(serialize_post(request, post), status=status.HTTP_201_CREATED))


class OrganizationPostDetailView(APIView):
    """`DELETE pages/organizations/<uuid>/posts/<uuid>/` (`offer.edit`)."""

    acting_context_exempt = "autorisé d'après le rôle réel dans l'organisation du chemin"
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ['delete', 'options']

    def delete(self, request, pk, post_id):
        parsed = parse_uuid(post_id)
        services.delete_post(request.user, pk, parsed)
        return _private(Response(status=status.HTTP_204_NO_CONTENT))


# --- Suivi ------------------------------------------------------------------------------------------------------

class NotifySerializer(serializers.Serializer):
    notify_posts = serializers.BooleanField()

    def to_internal_value(self, data):
        # BooleanField accepterait "yes", 1, etc. : on exige un booléen JSON ou un texte true/false.
        return super().to_internal_value(data)


class FollowListView(APIView):
    """`GET follows/` : mes abonnements (paginé)."""

    acting_context_exempt = "suivi toujours personnel"
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ['get', 'head', 'options']

    def get(self, request):
        context_type = None
        raw = request.query_params.get('type')
        if raw:
            context_type = services.PATH_TYPES.get(raw)
            if context_type is None:
                raise serializers.ValidationError({'type': ["Type inconnu : organization ou provider."]})
        paginator = StandardPagination()
        page = paginator.paginate_queryset(services.list_follows(request.user.pk, context_type), request, view=self)
        described = services.describe_targets(page)
        results = []
        for row in page:
            summary, available = described[(row.context_type, row.context_id)]
            results.append({
                'context_type': row.context_type, 'context_id': str(row.context_id),
                'display_name': summary.display_name if available else None,
                'photo': _media_url(request, summary.photo) if available else None,
                'org_type': summary.org_type if available else None,
                'notify_posts': row.notify_posts, 'followed_at': _iso(row.created_at), 'is_available': available,
            })
        return _private(paginator.get_paginated_response(results))


class FollowTargetView(APIView):
    """`GET`, `PUT`, `DELETE`, `PATCH` de `follows/<type>/<uuid>/` : suivi d'une organisation ou d'un prestataire."""

    acting_context_exempt = "suivi toujours personnel"
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ['get', 'put', 'patch', 'delete', 'head', 'options']

    def get(self, request, path_type, context_id):
        context_type, parsed = services.parse_target(path_type, context_id)
        services.require_public_target(context_type, parsed)
        row = services.get_follow(request.user.pk, context_type, parsed)
        return _private(Response({
            'following': row is not None, 'notify_posts': bool(row and row.notify_posts),
            'is_own_context': services.is_own_context(request.user.pk, context_type, parsed),
        }))

    def put(self, request, path_type, context_id):
        context_type, parsed = services.parse_target(path_type, context_id)
        row = services.follow(request.user, context_type, parsed)
        return _private(Response({
            'following': True, 'notify_posts': row.notify_posts,
            'followers_count': services.followers_count(context_type, parsed),
        }))

    def delete(self, request, path_type, context_id):
        context_type, parsed = services.parse_target(path_type, context_id)
        services.unfollow(request.user, context_type, parsed)
        public = services.get_public_target(context_type, parsed) is not None
        return _private(Response({
            'following': False, 'followers_count': services.followers_count(context_type, parsed) if public else None,
        }))

    def patch(self, request, path_type, context_id):
        context_type, parsed = services.parse_target(path_type, context_id)
        body = NotifySerializer(data=request.data)
        body.is_valid(raise_exception=True)
        row = services.set_notify_posts(request.user, context_type, parsed, body.validated_data['notify_posts'])
        return _private(Response({'following': True, 'notify_posts': row.notify_posts}))
