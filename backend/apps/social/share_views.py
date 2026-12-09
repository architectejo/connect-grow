"""Aperçus de partage Open Graph rendus côté serveur (L1-12-OG). Page HTML minimale pour les robots (WhatsApp,
Facebook…) ; les humains sont redirigés vers l'application React. Données issues des services publics des
domaines : jamais de prix privé, d'adresse ni de téléphone. Tout refus est le même 404."""
from django.conf import settings
from django.http import HttpResponse
from django.utils.html import escape
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView
from rest_framework.exceptions import APIException

from apps.campaigns import services as campaigns_services
from apps.events import services as events_services
from apps.jobs import services as jobs_services
from apps.marketplace import services as marketplace_services
from apps.marketplace.stats_views import PublicSellerProfileView, SellerProfileThrottle

KINDS = ('offer', 'seller', 'event', 'job', 'campaign')
CACHE_SECONDS = 60
DESCRIPTION_LIMIT = 200
SITE_NAME = marketplace_services.SITE_NAME


def front_base_url() -> str:
    """Base publique du front : `SOCIAL_PUBLIC_BASE_URL` (env), sinon le réglage marketplace."""
    return (getattr(settings, 'SOCIAL_PUBLIC_BASE_URL', '') or marketplace_services.get_public_site_url()).rstrip('/')


def _trunc(text):
    return marketplace_services.truncate_description(text or '', DESCRIPTION_LIMIT)


def _image(request, field):
    try:
        return request.build_absolute_uri(field.url) if field else None
    except ValueError:
        return None


def _meta(request, kind, ident):
    """Renvoie `(og_type, titre, description, image absolue ou None, chemin front)` ou None."""
    if kind == 'offer':
        meta = marketplace_services.get_offer_share_meta(ident)
        if meta is None:
            return None
        image = request.build_absolute_uri(meta.image_path) if meta.image_path else None
        return 'product', meta.title, meta.description, image, meta.path
    if kind == 'seller':
        ctype, _, cid = str(ident).partition('/')
        meta = marketplace_services.get_seller_share_meta(PublicSellerProfileView.PATH_TYPES.get(ctype), cid)
        if meta is None:
            return None
        image = request.build_absolute_uri(meta.image_path) if meta.image_path else None
        return 'profile', meta.title, meta.description, image, meta.path
    try:
        if kind == 'event':
            event = events_services.get_public_event(ident)
            return 'article', event.title, _trunc(event.description), _image(request, event.image), f'/events/{event.pk}'
        if kind == 'campaign':
            camp = campaigns_services.get_public_campaign(ident)
            return 'article', camp.title, _trunc(camp.description), _image(request, camp.image), f'/campaigns/{camp.pk}'
        if kind == 'job':
            job = jobs_services.get_public_offer(ident)
            return 'article', job.title, _trunc(job.description), None, f'/jobs/{job.pk}'
    except (APIException, ValueError, TypeError):
        return None
    except Exception as exc:  # identifiant mal formé (UUID invalide) : même 404
        if exc.__class__.__name__ == 'ValidationError':
            return None
        raise
    return None


def render_page(og_type, title, description, image, front_url) -> str:
    tags = [
        ('og:site_name', SITE_NAME), ('og:locale', marketplace_services.SHARE_LOCALE), ('og:type', og_type),
        ('og:title', title), ('og:description', description), ('og:url', front_url),
    ]
    if image:
        tags.append(('og:image', image))
    lines = [f'<meta property="{escape(k)}" content="{escape(v)}">' for k, v in tags]
    lines.append(f'<meta name="twitter:card" content="{"summary_large_image" if image else "summary"}">')
    lines.append(f'<meta name="twitter:title" content="{escape(title)}">')
    lines.append(f'<meta name="twitter:description" content="{escape(description)}">')
    if image:
        lines.append(f'<meta name="twitter:image" content="{escape(image)}">')
    url = escape(front_url)
    return (
        '<!doctype html>\n<html lang="fr"><head><meta charset="utf-8">'
        f'<title>{escape(title)} - {escape(SITE_NAME)}</title>\n' + '\n'.join(lines) + '\n'
        f'<meta name="description" content="{escape(description)}">\n'
        f'<link rel="canonical" href="{url}">\n'
        f'<meta http-equiv="refresh" content="0;url={url}"></head>\n'
        f'<body><p><a href="{url}">{escape(title)}</a></p></body></html>\n'
    )


class ShareView(APIView):
    """Public, sans cookie ni session ; GET seul."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [SellerProfileThrottle]

    def get(self, request, kind, ident):
        if kind not in KINDS:
            return self._not_found()
        meta = _meta(request, kind, ident)
        if meta is None:
            return self._not_found()
        og_type, title, description, image, path = meta
        front_url = f'{front_base_url()}{path}'
        response = HttpResponse(render_page(og_type, title, description, image, front_url),
                                content_type='text/html; charset=utf-8')
        response['Cache-Control'] = f'public, max-age={CACHE_SECONDS}'
        response['X-Content-Type-Options'] = 'nosniff'
        return response

    @staticmethod
    def _not_found():
        response = HttpResponse(
            '<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="robots" content="noindex">'
            '<title>Introuvable</title></head><body><p>Contenu introuvable.</p></body></html>',
            content_type='text/html; charset=utf-8', status=404)
        response['Cache-Control'] = 'public, max-age=30'
        return response


class ShareSellerView(ShareView):
    def get(self, request, ctype, cid):
        return super().get(request, 'seller', f'{ctype}/{cid}')
