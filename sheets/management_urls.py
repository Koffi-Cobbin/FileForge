from django.urls import path

from .views import (
    SheetEndpointDetailView,
    SheetEndpointListCreateView,
    SheetServiceAccountView,
)


urlpatterns = [
    path("", SheetEndpointListCreateView.as_view(), name="sheet-endpoint-list"),
    path("service-account/", SheetServiceAccountView.as_view(), name="sheet-service-account"),
    path("<int:pk>/", SheetEndpointDetailView.as_view(), name="sheet-endpoint-detail"),
]
