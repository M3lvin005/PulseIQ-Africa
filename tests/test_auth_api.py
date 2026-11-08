from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from pulseiq.auth_api import LoginBrowserBinding, create_auth_application
from pulseiq.http_security import HttpSecurityPolicy
from pulseiq.identity import (
    BrowserSessionKey,
    BrowserSessionPolicy,
    InMemoryOidcLoginRepository,
    OidcLoginError,
    OidcLoginService,
    OidcProviderPolicy,
    OidcVerifiedIdentity,
)
from pulseiq.identity.web import BrowserSessionCodec
from pulseiq.rate_limit import InMemoryRateLimitStore, RateLimitService

NOW = datetime(2026, 11, 3, 12, tzinfo=UTC)
ORIGIN = "https://app.pulseiq.africa"
ISSUER = "https://identity.example.com/tenant"
ACTOR = "00000000-0000-4000-8000-000000000001"


class Harness:
    def __init__(self) -> None:
        self.now = NOW
        self.verifications = 0
        self.fail = False
        self.verification_delay = timedelta(0)
        self.repository = InMemoryOidcLoginRepository([(ISSUER, "provisioned", ACTOR)])
        self.codec = BrowserSessionCodec(
            BrowserSessionKey("test", b"s" * 32, b"c" * 32),
            policy=BrowserSessionPolicy(frozenset({ORIGIN})),
        )
        self.policy = OidcProviderPolicy(
            ISSUER,
            "https://identity.example.com/authorize",
            "https://identity.example.com/token",
            "https://identity.example.com/jwks",
            "pulseiq",
            ORIGIN + "/auth/callback",
        )
        self.login = OidcLoginService(self.policy, self.repository, self, self.codec, clock=lambda: self.now)
        self.app = create_auth_application(
            login=self.login,
            provider=self.policy,
            binding=LoginBrowserBinding(b"b" * 32),
            limits=RateLimitService(InMemoryRateLimitStore(), subject_pepper=b"p" * 32, clock=lambda: self.now),
            security=HttpSecurityPolicy(ORIGIN, frozenset({ORIGIN})),
            clock=lambda: self.now,
        )

    def exchange_and_verify(self, **kwargs: Any) -> OidcVerifiedIdentity:
        self.verifications += 1
        self.now += self.verification_delay
        if self.fail:
            raise RuntimeError("private provider connection detail")
        return OidcVerifiedIdentity(
            ISSUER,
            "provisioned",
            ("pulseiq",),
            kwargs["expected_nonce"],
            self.now - timedelta(minutes=1),
            self.now + timedelta(minutes=20),
            ("pwd", "mfa"),
        )

    def request(
        self,
        path: str,
        *,
        method: str = "GET",
        headers: list[tuple[str, str]] | None = None,
    ) -> tuple[int, list[tuple[str, str]], str]:
        async def run() -> tuple[int, list[tuple[str, str]], str]:
            route, _, query = path.partition("?")
            sent = []

            async def receive() -> dict[str, Any]:
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(message: dict[str, Any]) -> None:
                sent.append(message)

            await self.app(
                {
                    "type": "http",
                    "asgi": {"version": "3.0"},
                    "http_version": "1.1",
                    "method": method,
                    "scheme": "https",
                    "server": ("app.pulseiq.africa", 443),
                    "client": ("127.0.0.1", 123),
                    "path": route,
                    "raw_path": route.encode(),
                    "root_path": "",
                    "query_string": query.encode(),
                    "headers": [(k.encode(), v.encode()) for k, v in (headers or [])],
                },
                receive,
                send,
            )
            return (
                sent[0]["status"],
                [(k.decode(), v.decode()) for k, v in sent[0]["headers"]],
                sent[1]["body"].decode(),
            )

        return asyncio.run(run())

    def start(self) -> tuple[str, str]:
        status, headers, _ = self.request("/auth/login", method="POST", headers=[("origin", ORIGIN)])
        assert status == 303
        values = dict(headers)
        state = parse_qs(urlsplit(values["location"]).query)["state"][0]
        return state, values["set-cookie"].split(";", 1)[0]


def test_signin_start_requires_same_origin_post_and_sets_secure_lax_binding() -> None:
    h = Harness()
    assert h.request("/auth/sign-in")[0] == 200
    assert h.request("/auth/login")[0] == 405
    for headers in [[], [("origin", "https://other.example")], [("origin", ORIGIN), ("sec-fetch-site", "cross-site")]]:
        assert h.request("/auth/login", method="POST", headers=headers)[0] == 403
    assert not h.repository.transactions
    status, headers, _ = h.request("/auth/login", method="POST", headers=[("origin", ORIGIN)])
    assert status == 303
    cookie = dict(headers)["set-cookie"]
    assert cookie.startswith("__Host-pulseiq_login=")
    assert all(value in cookie for value in ["Secure", "HttpOnly", "SameSite=Lax", "Path=/"])
    assert "no-store" in dict(headers)["cache-control"]


def test_valid_callback_commits_session_clears_binding_and_never_follows_return_url() -> None:
    h = Harness()
    state, cookie = h.start()
    callback = "/auth/callback?" + urlencode({"state": state, "code": "secret-code", "iss": ISSUER})
    status, headers, body = h.request(callback, headers=[("cookie", cookie)])
    assert status == 303 and dict(headers)["location"] == "/workspace"
    cookies = [value for key, value in headers if key == "set-cookie"]
    assert len(cookies) == 2
    session = next(value for value in cookies if value.startswith("__Host-pulseiq_session="))
    assert h.codec.authenticate(session.split(";", 1)[0], now=NOW).actor_id == ACTOR
    assert any("Max-Age=0" in value for value in cookies)
    assert "secret-code" not in body and "secret-code" not in repr(headers)
    assert h.request(callback, headers=[("cookie", cookie)])[0] == 403
    assert len(h.repository.authentication_events) == 1


@pytest.mark.parametrize("change", ["missing", "different-browser", "tamper", "duplicate", "expired"])
def test_binding_denied_before_provider_exchange(change: str) -> None:
    h = Harness()
    state, cookie = h.start()
    if change == "missing":
        cookie = ""
    elif change == "different-browser":
        _, cookie = h.start()
    elif change == "tamper":
        cookie = cookie[:-1] + ("a" if cookie[-1] != "a" else "b")
    elif change == "duplicate":
        cookie += "; " + cookie
    elif change == "expired":
        h.now += timedelta(minutes=11)
    status, _, _ = h.request(
        "/auth/callback?" + urlencode({"state": state, "code": "secret"}), headers=[("cookie", cookie)]
    )
    assert status == 403 and h.verifications == 0
    assert not h.repository.authentication_events


@pytest.mark.parametrize(
    "extra", ["&state=duplicate", "&iss=https://other.example", "&return_url=https://other.example", "&error=denied"]
)
def test_ambiguous_or_foreign_callback_never_exchanges_code(extra: str) -> None:
    h = Harness()
    state, cookie = h.start()
    assert (
        h.request(
            "/auth/callback?" + urlencode({"state": state, "code": "secret"}) + extra, headers=[("cookie", cookie)]
        )[0]
        == 403
    )
    assert h.verifications == 0


def test_dependency_failure_has_no_partial_success_or_details() -> None:
    h = Harness()
    state, cookie = h.start()
    h.fail = True
    status, headers, body = h.request(
        "/auth/callback?" + urlencode({"state": state, "code": "secret"}), headers=[("cookie", cookie)]
    )
    assert status == 503
    assert "private" not in body and "secret" not in body
    assert not any(value.startswith("__Host-pulseiq_session=") for key, value in headers if key == "set-cookie")
    assert not h.repository.authentication_events


def test_login_binding_rejects_short_keys_invalid_states_and_bad_lifetimes() -> None:
    with pytest.raises(ValueError):
        LoginBrowserBinding(b"short")
    binding = LoginBrowserBinding(b"b" * 32)
    with pytest.raises(ValueError):
        binding.issue("bad", expires_at=NOW + timedelta(minutes=10), now=NOW)
    with pytest.raises(ValueError):
        binding.issue("s" * 43, expires_at=NOW + timedelta(hours=1), now=NOW)
    with pytest.raises(OidcLoginError):
        binding.validate("bad", None, now=NOW)


def test_provider_exchange_crossing_transaction_expiry_cannot_issue_session() -> None:
    h = Harness()
    state, cookie = h.start()
    h.verification_delay = timedelta(minutes=11)
    status, headers, _ = h.request(
        "/auth/callback?" + urlencode({"state": state, "code": "synthetic"}), headers=[("cookie", cookie)]
    )
    assert status == 403
    assert not any(value.startswith("__Host-pulseiq_session=") for key, value in headers if key == "set-cookie")
    assert h.repository.authentication_events[0].reason_code == "login_transaction_expired"


def test_start_rate_limit_and_duplicate_headers_do_not_start_extra_flows() -> None:
    h = Harness()
    assert h.request("/auth/login", method="POST", headers=[("origin", ORIGIN), ("origin", ORIGIN)])[0] == 403
    assert not h.repository.transactions
    for _ in range(9):
        h.start()
    status, headers, _ = h.request("/auth/login", method="POST", headers=[("origin", ORIGIN)])
    assert status == 429 and int(dict(headers)["retry-after"]) > 0
    assert len(h.repository.transactions) == 9


def test_callback_duplicate_cookie_header_and_oversized_query_fail_before_exchange() -> None:
    h = Harness()
    state, cookie = h.start()
    callback = "/auth/callback?" + urlencode({"state": state, "code": "synthetic"})
    assert h.request(callback, headers=[("cookie", cookie), ("cookie", cookie)])[0] == 403
    assert h.request(callback + "&session_state=" + "x" * 9000, headers=[("cookie", cookie)])[0] == 403
    assert h.verifications == 0


def test_bound_provider_denial_consumes_flow_without_storing_provider_error_text() -> None:
    h = Harness()
    state, cookie = h.start()
    path = "/auth/callback?" + urlencode({"state": state, "error": "access_denied", "error_description": "private"})
    status, headers, body = h.request(path, headers=[("cookie", cookie)])
    assert status == 403 and h.verifications == 0
    assert "private" not in body
    assert h.repository.authentication_events[0].reason_code == "provider_cancelled"
    assert any("Max-Age=0" in value for key, value in headers if key == "set-cookie")
    assert h.request(path, headers=[("cookie", cookie)])[0] == 403
    assert len(h.repository.authentication_events) == 1


def test_signed_provider_token_reaches_authoritative_session_and_wrong_signer_does_not() -> None:
    import json

    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    from pulseiq.identity.oidc_verifier import Rs256OidcTokenVerifier
    from pulseiq.identity.web import BrowserRequestAuthenticator

    h = Harness()
    signing = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    wrong = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    class Transport:
        invalid_signature = False

        def post_form(self, url: str, fields: dict[str, str]) -> dict[str, Any]:
            assert url == h.policy.token_endpoint
            pending = h.repository.transactions[-1]
            assert fields["code_verifier"] == pending.code_verifier
            payload = {
                "iss": ISSUER,
                "sub": "provisioned",
                "aud": "pulseiq",
                "nonce": pending.nonce,
                "iat": int(NOW.timestamp()),
                "auth_time": int(NOW.timestamp()),
                "exp": int((NOW + timedelta(minutes=20)).timestamp()),
                "amr": ["pwd", "mfa"],
            }
            token = jwt.encode(
                payload, wrong if self.invalid_signature else signing, algorithm="RS256", headers={"kid": "current"}
            )
            return {"id_token": token, "access_token": "synthetic", "token_type": "Bearer"}

        def get_json(self, url: str) -> dict[str, Any]:
            assert url == h.policy.jwks_uri
            return {
                "keys": [
                    {
                        **json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(signing.public_key())),
                        "kid": "current",
                        "alg": "RS256",
                    }
                ]
            }

    transport = Transport()
    verified_login = OidcLoginService(
        h.policy,
        h.repository,
        Rs256OidcTokenVerifier(h.policy, transport, mfa_amr_values=frozenset({"mfa"})),
        h.codec,
        clock=lambda: h.now,
    )
    h.app = create_auth_application(
        login=verified_login,
        provider=h.policy,
        binding=LoginBrowserBinding(b"b" * 32),
        limits=RateLimitService(InMemoryRateLimitStore(), subject_pepper=b"p" * 32, clock=lambda: h.now),
        security=HttpSecurityPolicy(ORIGIN, frozenset({ORIGIN})),
        clock=lambda: h.now,
    )
    state, cookie = h.start()
    status, headers, _ = h.request(
        "/auth/callback?" + urlencode({"state": state, "code": "synthetic"}), headers=[("cookie", cookie)]
    )
    assert status == 303
    session = next(
        value.split(";", 1)[0]
        for key, value in headers
        if key == "set-cookie" and value.startswith("__Host-pulseiq_session=")
    )
    assert BrowserRequestAuthenticator(h.codec, h.repository).authenticate(session, now=NOW).actor_id == ACTOR
    transport.invalid_signature = True
    state, cookie = h.start()
    assert (
        h.request("/auth/callback?" + urlencode({"state": state, "code": "synthetic"}), headers=[("cookie", cookie)])[0]
        == 403
    )
    assert [event.outcome for event in h.repository.authentication_events] == ["succeeded", "failed"]
