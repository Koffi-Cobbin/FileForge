from __future__ import annotations

from rest_framework import serializers

from .models import SheetEndpoint


class SheetEndpointCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    sheet_url = serializers.CharField()
    tab_name = serializers.CharField(max_length=100)
    is_public_sheet = serializers.BooleanField(default=False)
    allow_get = serializers.BooleanField(default=True)
    allow_post = serializers.BooleanField(default=False)
    allow_put = serializers.BooleanField(default=False)
    allow_delete = serializers.BooleanField(default=False)
    read_requires_key = serializers.BooleanField(default=False)

    def validate_sheet_url(self, value: str) -> str:
        import re
        match = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]+)", value)
        if not match:
            raise serializers.ValidationError("Not a valid Google Sheets URL")
        return value

    def validate_name(self, value: str) -> str:
        if not value.strip():
            raise serializers.ValidationError("This field may not be blank.")
        return value

    def validate_tab_name(self, value: str) -> str:
        if not value.strip():
            raise serializers.ValidationError("This field may not be blank.")
        return value


class SheetEndpointPatchSerializer(serializers.ModelSerializer):
    class Meta:
        model = SheetEndpoint
        fields = (
            "name",
            "tab_name",
            "is_public_sheet",
            "allow_get",
            "allow_post",
            "allow_put",
            "allow_delete",
            "read_requires_key",
            "is_active",
        )

    def validate_name(self, value: str) -> str:
        if not value.strip():
            raise serializers.ValidationError("This field may not be blank.")
        return value

    def validate_tab_name(self, value: str) -> str:
        if not value.strip():
            raise serializers.ValidationError("This field may not be blank.")
        return value


class SheetEndpointSerializer(serializers.ModelSerializer):
    endpoint_url = serializers.SerializerMethodField()

    class Meta:
        model = SheetEndpoint
        fields = (
            "id",
            "name",
            "slug",
            "spreadsheet_id",
            "tab_name",
            "is_public_sheet",
            "allow_get",
            "allow_post",
            "allow_put",
            "allow_delete",
            "read_requires_key",
            "is_active",
            "endpoint_url",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "slug",
            "spreadsheet_id",
            "created_at",
            "updated_at",
        )

    def get_endpoint_url(self, obj: SheetEndpoint) -> str:
        request = self.context.get("request")
        if request is None:
            return f"/api/sheets/{obj.slug}/"
        return request.build_absolute_uri(f"/api/sheets/{obj.slug}/")
