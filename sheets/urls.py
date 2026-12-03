from django.urls import path

from .views import SheetDataView


urlpatterns = [
    path("<slug:slug>/", SheetDataView.as_view(), name="sheet-data"),
    path("<slug:slug>/<int:row_id>/", SheetDataView.as_view(), name="sheet-row"),
]
