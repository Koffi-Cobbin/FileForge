"""Renderers shared by the FileForge HTTP API."""
from __future__ import annotations

from rest_framework.renderers import BrowsableAPIRenderer


class ReadOnlyBrowsableAPIRenderer(BrowsableAPIRenderer):
    """A browsable API page that only displays the response.

    Browsers get the familiar DRF HTML page for a request, but the page omits
    every HTML form.  The write forms cannot work on the data plane anyway:
    writes require an ``Authorization: Bearer ffk_...`` header that a plain
    browser form cannot send.  API clients continue to negotiate
    ``JSONRenderer``.
    """

    template = "rest_framework/read_only_api.html"

    def show_form_for_method(self, view, method, request, obj):
        # Suppress both serializer-backed forms and DRF's generic raw-data
        # forms (POST/PUT/PATCH), as well as the DELETE/OPTIONS buttons.
        return False

    def get_context(self, data, accepted_media_type, renderer_context):
        context = super().get_context(data, accepted_media_type, renderer_context)
        context["display_edit_forms"] = False
        return context
