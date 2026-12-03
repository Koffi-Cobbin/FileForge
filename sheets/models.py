from __future__ import annotations

from django.db import models

from fileforge_auth.models import App


class SheetEndpoint(models.Model):
    app = models.ForeignKey(
        App,
        on_delete=models.CASCADE,
        related_name="sheet_endpoints",
    )
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=50, unique=True, db_index=True)
    spreadsheet_id = models.CharField(max_length=100)
    tab_name = models.CharField(max_length=100)
    is_public_sheet = models.BooleanField(default=False)
    allow_get = models.BooleanField(default=True)
    allow_post = models.BooleanField(default=False)
    allow_put = models.BooleanField(default=False)
    allow_delete = models.BooleanField(default=False)
    read_requires_key = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=("app", "created_at")),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.slug})"
