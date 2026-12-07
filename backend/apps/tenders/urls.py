from django.urls import path

from . import views

ORG = 'organizations/<uuid:org_id>/tenders/'

urlpatterns = [
    path('', views.PublicTenderListView.as_view(), name='tender_list'),
    path('<uuid:tender_id>/', views.PublicTenderDetailView.as_view(), name='tender_detail'),
    path('<uuid:tender_id>/submissions/', views.SubmitView.as_view(), name='tender_submit'),
    path('<uuid:tender_id>/my-submission/', views.MySubmissionView.as_view(), name='tender_my_submission'),
    path('submissions/mine/', views.MySubmissionsView.as_view(), name='tender_my_submissions'),
    path('submissions/<uuid:submission_id>/document/', views.DocumentDownloadView.as_view(), name='tender_document'),
    path(ORG, views.OrganizationTendersView.as_view(), name='tender_org_list'),
    path(ORG + '<uuid:tender_id>/', views.OrganizationTenderDetailView.as_view(), name='tender_org_detail'),
    path(ORG + '<uuid:tender_id>/cancel/', views.CancelTenderView.as_view(), name='tender_org_cancel'),
    path(ORG + '<uuid:tender_id>/award/', views.AwardTenderView.as_view(), name='tender_org_award'),
    path(ORG + '<uuid:tender_id>/submissions/', views.ReceivedSubmissionsView.as_view(), name='tender_org_submissions'),
]
