"""Proxy-safe browser presentation; never change API or resource semantics.

The original status is retained in headers and logs because the fixed proxy
would replace HTML error bodies. Authorization and transaction decisions have
already been made when this response-only policy runs.
"""
import logging

from django.http import HttpResponseRedirect
from django.urls import Resolver404, resolve
from django.utils.cache import patch_vary_headers

LOGGER = logging.getLogger(__name__)
GUI_ROUTE_PREFIXES = ("python-ui-", "public-password-")
GUI_ROUTES = frozenset({"public-register", "privacy-notice", "imprint"})
RESOURCE_ROUTES = frozenset({"python-ui-device-map"})


def _route(request):
    match = getattr(request, "resolver_match", None)
    if match is None and hasattr(request, "path_info"):
        try:
            match = resolve(request.path_info)
        except Resolver404:
            pass
    return getattr(match, "url_name", "") or ""


def _browser(request):
    headers = getattr(request, "headers", {})
    return ("text/html" in headers.get("Accept", "").lower()
            or headers.get("HX-Request") == "true")


class BrowserFormErrorMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        original = response.status_code
        if not 400 <= original < 600 or response.streaming:
            return response
        route = _route(request)
        browser = _browser(request)
        rendered = getattr(response, "_ui_rendered", False)
        gui = route.startswith(GUI_ROUTE_PREFIXES) or route in GUI_ROUTES
        if route in RESOURCE_ROUTES:
            return response
        # Unknown browser pages already rendered by Django may be adapted, but
        # never turn unknown API URLs or missing static assets into HTML success.
        if not gui:
            if not (route == "frontend-fallback" and rendered and browser):
                return response
            from .frontend import _API_PREFIXES
            prefix = request.path_info.strip("/").split("/", 1)[0].casefold()
            if prefix in _API_PREFIXES or prefix == "static":
                return response
        content_type = response.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if not rendered and browser:
            # Framework/early middleware errors (method, size, cross-site guard)
            # get a safe generic page. Never copy raw exception or response text.
            from .python_ui import _render
            messages = {
                401: "Ihre Sitzung ist abgelaufen. Bitte melden Sie sich erneut an.",
                403: "Keine Berechtigung.",
                404: "Die angeforderte Seite wurde nicht gefunden.",
                413: "Datei oder Anfrage ist zu gross.",
            }
            message = messages.get(original, "Aktion nicht abgeschlossen" if original < 500
                                   else "Ein technischer Fehler ist aufgetreten. Bitte versuchen Sie es später erneut.")
            user = getattr(request, "_ui_user", None)
            replacement = _render(request, "error.html", {"message": message, "private": bool(user), "user": user}, status=original)
            for header in ("Retry-After", "Allow", "WWW-Authenticate", "Referrer-Policy"):
                if response.has_header(header):
                    replacement[header] = response[header]
            response = replacement
        elif content_type != "text/html" or not rendered:
            return response
        headers = getattr(request, "headers", {})
        htmx = headers.get("HX-Request") == "true"
        if original == 401 and browser and request.method == "GET":
            from .python_ui import _prefix, settings
            login_url = _prefix(request) + "/login/"
            if request.COOKIES.get(settings.auth_cookie_name) or headers.get("Authorization"):
                login_url += "?session_expired=1"
            if htmx:
                response["HX-Redirect"] = login_url
            else:
                response = HttpResponseRedirect(login_url)
        # HTMX must not insert a complete layout into a list or pagination row.
        # Replace the main region for full-page errors; normal fragments stay local.
        if htmx and not response.has_header("HX-Redirect") and getattr(response, "_ui_full_page", False):
            response["HX-Retarget"] = "#content"
            response["HX-Reselect"] = "#content"
            response["HX-Reswap"] = "outerHTML"
        if response.status_code != 302:
            response.status_code = 200
        response["X-UI-Original-Status"] = str(original)
        response["X-UI-Outcome"] = "error"
        response["Cache-Control"] = "private, no-store"
        patch_vary_headers(response, ("Accept", "HX-Request"))
        LOGGER.log(logging.ERROR if original >= 500 else logging.WARNING,
                   "Browser error response adapted: route=%s original_status=%s", route, original)
        return response
