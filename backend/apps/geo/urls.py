from django.urls import path

from .views import ConsentView, PointView, ProvenanceView

urlpatterns = [
    path('consent/', ConsentView.as_view(), name='geo_consent'),
    path('points/<str:kind>/<uuid:pk>/', PointView.as_view(), name='geo_point'),
    path('provenance/<str:kind>/<uuid:pk>/', ProvenanceView.as_view(), name='geo_provenance'),
]
