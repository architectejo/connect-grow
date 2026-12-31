from django.urls import path

from . import views

ORG = 'organizations/<uuid:org_id>/offers/'

urlpatterns = [
    path('offers/', views.PublicOfferListView.as_view(), name='job_offer_list'),
    path('offers/<uuid:offer_id>/', views.PublicOfferDetailView.as_view(), name='job_offer_detail'),
    path('offers/<uuid:offer_id>/apply/', views.ApplyView.as_view(), name='job_apply'),
    path('offers/<uuid:offer_id>/my-application/', views.MyApplicationForOfferView.as_view(), name='job_my_application'),
    path('applications/mine/', views.MyApplicationsView.as_view(), name='job_my_applications'),
    path('applications/<uuid:application_id>/', views.ApplicationStatusView.as_view(), name='job_application_status'),
    path('applications/<uuid:application_id>/withdraw/', views.WithdrawView.as_view(), name='job_application_withdraw'),
    path('applications/<uuid:application_id>/cv/', views.CvDownloadView.as_view(), name='job_application_cv'),
    path('organizations/<uuid:org_id>/offer-form/', views.OfferFormView.as_view(), name='job_org_offer_form'),
    path(ORG, views.OrganizationOffersView.as_view(), name='job_org_offers'),
    path(ORG + '<uuid:offer_id>/', views.OrganizationOfferDetailView.as_view(), name='job_org_offer'),
    path(ORG + '<uuid:offer_id>/applications/', views.OfferApplicationsView.as_view(), name='job_org_applications'),
]
