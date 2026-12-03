from django.contrib import admin

from .models import SheetEndpoint


@admin.register(SheetEndpoint)
class SheetEndpointAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "slug",
        "app",
        "tab_name",
        "is_active",
        "is_public_sheet",
    )
    list_filter = ("is_active", "is_public_sheet")
    search_fields = ("name", "slug", "spreadsheet_id")
