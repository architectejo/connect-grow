from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from rest_framework.permissions import AllowAny
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from apps.identity.admin_password import admin_password_change

urlpatterns = [
    path('admin/password_change/', admin_password_change),  # avant `admin/`, dont elle remplace la page (SEC-ADMIN-COMPTE)
    path('admin/', admin.site.urls),
    path('api/v1/home/', include('apps.home.urls')),
    path('api/v1/jobs/', include('apps.jobs.urls')),
    path('api/v1/tenders/', include('apps.tenders.urls')),
    # Tout l'API est sous `api/v1/` (ADR 0007) ; l'ancien préfixe `api/` n'est plus servi.
    path('api/v1/marketplace/', include('apps.catalog.urls')),
    path('api/v1/marketplace/', include('apps.marketplace.urls')),
    path('api/v1/config/', include('apps.marketplace.urls_config')),
    path('api/v1/accounts/', include('apps.identity.urls')),
    path('api/v1/', include('apps.follows.urls')),
    path('api/v1/payments/', include('apps.payments.urls')),
    path('api/v1/events/', include('apps.events.urls')),
    path('api/v1/geo/', include('apps.geo.urls')),
    path('api/v1/campaigns/', include('apps.campaigns.urls')),
    path('api/v1/subscriptions/', include('apps.subscriptions.urls')),
    path('api/v1/social/', include('apps.social.urls')),
    path('api/v1/share/', include('apps.social.urls_share')),  # aperçus Open Graph HTML (L1-12-OG)
    path('api/v1/support/', include('apps.support.urls')),
    # Plans et droits commerciaux, promotions « Sponsorisé » : servis par l'app `payments` (démo, voir ADR 0009).
    path('api/v1/entitlements/', include('apps.payments.urls_plans')),
    path('api/v1/promotions/', include('apps.payments.urls_promotions')),
    path('api/v1/stats/', include('apps.visibility.urls')),  # graphiques de visibilité et export CSV (L1-14)
    # Interactions : servies par plusieurs domaines.
    path('api/v1/interactions/', include('apps.reviews.urls')),
    path('api/v1/interactions/', include('apps.marketplace.urls_interactions')),
    path('api/v1/interactions/', include('apps.messaging.urls')),
    path('api/v1/interactions/', include('apps.notifications.urls')),
    # Back-office (L1-15) : interrupteurs, seconde authentification, finance. Personnel seul, jamais public.
    path('api/v1/backoffice/', include('apps.identity.urls_backoffice')),
    path('api/v1/backoffice/', include('apps.payments.urls_backoffice')),
    path('api/v1/moderation/forbidden-items/', include('apps.catalog.urls_forbidden')),
    path('api/v1/moderation/', include('apps.moderation.urls')),
    # Documentation OpenAPI (ADR 0007) : le schéma est de la structure (aucune donnée), toujours servi.
    path('api/v1/schema/', SpectacularAPIView.as_view(permission_classes=[AllowAny]), name='schema'),
]

# L'interface Swagger charge ses assets depuis un CDN : réservée au développement (DEBUG).
if settings.DEBUG:
    urlpatterns += [
        path('api/v1/docs/', SpectacularSwaggerView.as_view(url_name='schema', permission_classes=[AllowAny]), name='docs'),
    ]

# Une seule fois suffit, et seulement si DEBUG est True
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)