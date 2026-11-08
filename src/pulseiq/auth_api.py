"""Browser-bound OIDC redirects; host owns verifier, stores and lifecycle."""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Callable
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

from pulseiq.http_security import HttpSecurityPolicy, create_csp_nonce, security_headers
from pulseiq.identity import OidcLoginError, OidcLoginService, OidcProviderPolicy
from pulseiq.rate_limit import RateLimitScope, RateLimitService

_BINDING_COOKIE = "__Host-pulseiq_login"
_STATE = re.compile(r"^[A-Za-z0-9_-]{32,256}$")


class LoginBrowserBinding:
    """HMAC-protected state digest, valid only for the initiating browser cookie.

    The cookie is HttpOnly, Secure, host-only and Lax for a top-level IdP GET
    callback. One-time consumption is enforced by the durable login repository.
    Signing key must be distinct from session/CSRF/cursor keys.
    """

    def __init__(self, key: bytes) -> None:
        if len(key) < 32:
            raise ValueError("Login binding key requires at least 256 bits.")
        self._key = key

    def issue(self, state: str, *, expires_at: datetime, now: datetime) -> str:
        if not _STATE.fullmatch(state) or expires_at.tzinfo is None or now.tzinfo is None:
            raise ValueError("Invalid login browser binding.")
        lifetime = int((expires_at - now).total_seconds())
        if not 1 <= lifetime <= 900:
            raise ValueError("Login binding lifetime is outside policy.")
        payload = f"v1.{int(expires_at.timestamp())}.{hashlib.sha256(state.encode()).hexdigest()}"
        signature = hmac.new(self._key, payload.encode(), hashlib.sha256).hexdigest()
        return f"{_BINDING_COOKIE}={payload}.{signature}; Path=/; Max-Age={lifetime}; Secure; HttpOnly; SameSite=Lax"

    def validate(self, state: str, cookie: str | None, *, now: datetime) -> None:
        try:
            if not _STATE.fullmatch(state) or now.tzinfo is None or not cookie or len(cookie) > 8192:
                raise ValueError
            matches = [
                part.strip().partition("=")[2]
                for part in cookie.split(";")
                if part.strip().partition("=")[0] == _BINDING_COOKIE
            ]
            if len(matches) != 1:
                raise ValueError
            version, expiry, digest, signature = matches[0].split(".")
            payload = f"{version}.{expiry}.{digest}"
            expected = hmac.new(self._key, payload.encode(), hashlib.sha256).hexdigest()
            if (
                version != "v1"
                or not hmac.compare_digest(signature, expected)
                or not int(now.timestamp()) < int(expiry) <= int(now.timestamp()) + 900
                or not hmac.compare_digest(digest, hashlib.sha256(state.encode()).hexdigest())
            ):
                raise ValueError
        except (ValueError, TypeError, UnicodeError) as exc:
            raise OidcLoginError("browser_binding_invalid") from exc

    @staticmethod
    def clear() -> str:
        return f"{_BINDING_COOKIE}=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Lax"


def create_auth_application(
    *,
    login: OidcLoginService,
    provider: OidcProviderPolicy,
    binding: LoginBrowserBinding,
    limits: RateLimitService,
    security: HttpSecurityPolicy,
    clock: Callable[[], datetime],
) -> Starlette:
    """Serve at the origin root; no proxy trust, provider clients or secrets inferred.

    The host must suppress callback query strings in access/proxy logs and pass
    an authoritative client address after its explicit trusted-proxy boundary.
    Post-login navigation is fixed; submitted return URLs are never followed.
    """
    if provider.redirect_uri != security.app_origin + "/auth/callback":
        raise ValueError("OIDC callback must match the fixed application callback.")

    def header(request: Request[Any], name: str) -> str | None:
        values = request.headers.getlist(name)
        if len(values) > 1:
            raise OidcLoginError("ambiguous_request")
        return values[0] if values else None

    def page(message: str, status: int, request_id: str) -> HTMLResponse:
        # Only code-owned messages and UUID request IDs enter HTML.
        return HTMLResponse(
            '<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            "<title>Sign in · PulseIQ Africa</title><main><h1>PulseIQ Africa</h1>"
            f'<p role="status">{message}</p>'
            '<form action="/auth/login" method="post"><button type="submit">Continue to secure sign-in</button></form>'
            f"<p>Request reference: {request_id}</p></main></html>",
            status_code=status,
        )

    async def handle(request: Request[Any]) -> Response:
        request_id = str(uuid4())
        clear_binding = False
        try:
            path = request.url.path
            expected_method = "POST" if path == "/auth/login" else "GET"
            if request.method != expected_method:
                response: Response = page("Use the sign-in page to continue.", 405, request_id)
                response.headers["Allow"] = expected_method
            elif path == "/auth/sign-in":
                if request.query_params:
                    raise OidcLoginError("ambiguous_request")
                response = page("Sign in with your provisioned workspace identity.", 200, request_id)
            else:
                if request.client is None:
                    raise OidcLoginError("client_address_required")
                rate_scope = RateLimitScope.LOGIN_IP if path == "/auth/login" else RateLimitScope.OIDC_CALLBACK_IP
                allowance = await run_in_threadpool(
                    limits.check,
                    rate_scope,
                    subject=request.client.host,
                    request_id=request_id,
                )
                if not allowance.allowed:
                    response = page("Too many sign-in attempts. Wait before trying again.", 429, request_id)
                    response.headers["Retry-After"] = str(allowance.retry_after_seconds)
                elif path == "/auth/login":
                    if (
                        header(request, "origin") != security.app_origin
                        or header(request, "sec-fetch-site") not in {None, "same-origin"}
                        or request.query_params
                    ):
                        raise OidcLoginError("origin_denied")
                    start = await run_in_threadpool(login.start)
                    authorization = urlsplit(start.authorization_url)
                    expected = urlsplit(provider.authorization_endpoint)
                    query = parse_qs(authorization.query)
                    if (
                        (authorization.scheme, authorization.netloc, authorization.path)
                        != (expected.scheme, expected.netloc, expected.path)
                        or query.get("client_id") != [provider.client_id]
                        or query.get("redirect_uri") != [provider.redirect_uri]
                    ):
                        raise OidcLoginError("provider_configuration_invalid")
                    state = query["state"][0]
                    cookie = binding.issue(state, expires_at=start.expires_at, now=clock())
                    response = RedirectResponse(start.authorization_url, status_code=303)
                    response.headers.append("Set-Cookie", cookie)
                else:
                    params = request.query_params
                    if (
                        len(request.scope.get("query_string", b"")) > 8192
                        or any(
                            key
                            not in {"code", "state", "iss", "error", "error_description", "error_uri", "session_state"}
                            or len(params.getlist(key)) != 1
                            for key in params
                        )
                        or ("code" in params) == ("error" in params)
                        or not (params.get("code") or params.get("error"))
                        or params.get("iss", provider.issuer) != provider.issuer
                    ):
                        raise OidcLoginError("provider_response_invalid")
                    state = params.get("state", "")
                    binding.validate(state, header(request, "cookie"), now=clock())
                    clear_binding = True
                    if "error" in params:
                        await run_in_threadpool(login.cancel, state=state, request_id=request_id)
                        response = page("Sign-in was not completed. You can start a new attempt.", 403, request_id)
                    else:
                        result = await run_in_threadpool(
                            login.complete,
                            state=state,
                            authorization_code=params["code"],
                            request_id=request_id,
                        )
                        response = RedirectResponse("/workspace", status_code=303)
                        response.headers.append("Set-Cookie", result.browser_session.set_cookie)
        except (OidcLoginError, ValueError, KeyError):
            response = page("Sign-in could not be completed. Start a new sign-in attempt.", 403, request_id)
        except Exception:
            response = page("Sign-in is temporarily unavailable. Try again later.", 503, request_id)
        if clear_binding:
            response.headers.append("Set-Cookie", binding.clear())
        response.headers.update(security_headers(security, csp_nonce=create_csp_nonce(), authenticated=True))
        response.headers["X-Request-ID"] = request_id
        return response

    return Starlette(
        debug=False,
        routes=[
            Route(path, handle, methods=["GET", "POST", "HEAD", "OPTIONS", "PUT", "PATCH", "DELETE"])
            for path in ("/auth/sign-in", "/auth/login", "/auth/callback")
        ],
    )
