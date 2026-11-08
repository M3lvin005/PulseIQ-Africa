from __future__ import annotations

import base64
import copy
import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from pulseiq.identity import OidcProviderPolicy, OidcVerificationError
from pulseiq.identity.oidc_verifier import OidcHttpsTransport, Rs256OidcTokenVerifier

NOW = datetime(2026, 11, 3, 12, tzinfo=UTC)
POLICY = OidcProviderPolicy(
    "https://identity.example.com/tenant",
    "https://identity.example.com/authorize",
    "https://identity.example.com/token",
    "https://identity.example.com/jwks",
    "pulseiq",
    "https://app.pulseiq.africa/auth/callback",
)
NONCE, VERIFIER, CODE, ACCESS = "n" * 43, "v" * 64, "one-use-code", "temporary-access-token"


@pytest.fixture(scope="module")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def claims() -> dict[str, Any]:
    return {
        "iss": POLICY.issuer,
        "sub": "provisioned-subject",
        "aud": "pulseiq",
        "nonce": NONCE,
        "iat": int(NOW.timestamp()),
        "auth_time": int((NOW - timedelta(minutes=1)).timestamp()),
        "exp": int((NOW + timedelta(minutes=20)).timestamp()),
        "amr": ["pwd", "mfa"],
    }


class Transport:
    def __init__(self, key: rsa.RSAPrivateKey, *, payload: dict[str, Any] | None = None) -> None:
        self.response = {
            "id_token": jwt.encode(payload or claims(), key, algorithm="RS256", headers={"kid": "current"}),
            "access_token": ACCESS,
            "token_type": "Bearer",
        }
        public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
        self.keys = {"keys": [{**public, "kid": "current", "alg": "RS256", "use": "sig"}]}
        self.posts: list[tuple[str, dict[str, str]]] = []
        self.gets: list[str] = []

    def post_form(self, url: str, fields: dict[str, str]) -> dict[str, Any]:
        self.posts.append((url, fields))
        return self.response

    def get_json(self, url: str) -> dict[str, Any]:
        self.gets.append(url)
        return self.keys


def verify(transport: Transport, **kwargs: Any) -> Any:
    return Rs256OidcTokenVerifier(POLICY, transport, mfa_amr_values=frozenset({"mfa"}), **kwargs).exchange_and_verify(
        authorization_code=CODE,
        code_verifier=VERIFIER,
        redirect_uri=POLICY.redirect_uri,
        expected_nonce=NONCE,
        now=NOW,
    )


def test_actual_signature_exchange_context_and_verified_identity(signing_key: rsa.RSAPrivateKey) -> None:
    transport = Transport(signing_key)
    result = verify(transport, client_secret="configured-client-secret")
    assert result.subject == "provisioned-subject"
    assert result.authentication_methods == ("pwd", "mfa")
    assert transport.gets == [POLICY.jwks_uri]
    assert transport.posts == [
        (
            POLICY.token_endpoint,
            {
                "grant_type": "authorization_code",
                "code": CODE,
                "code_verifier": VERIFIER,
                "client_id": "pulseiq",
                "redirect_uri": POLICY.redirect_uri,
                "client_secret": "configured-client-secret",
            },
        )
    ]


@pytest.mark.parametrize(
    "patch",
    [
        {"iss": "https://other.example"},
        {"aud": "other-client"},
        {"nonce": "x" * 43},
        {"exp": int(NOW.timestamp())},
        {"exp": "9999999999"},
        {"iat": True},
        {"iat": int(NOW.timestamp()) + 60},
        {"auth_time": int(NOW.timestamp()) - 601},
        {"auth_time": int(NOW.timestamp()) + 60},
        {"nbf": int(NOW.timestamp()) + 60},
        {"amr": ["pwd", "otp"]},
        {"amr": "mfa"},
        {"sub": 123},
        {"aud": ["pulseiq", "other"]},
        {"aud": ["pulseiq", "other"], "azp": "other"},
        {"aud": ["pulseiq", "pulseiq"]},
        {"azp": "other"},
        {"at_hash": "bad"},
        {"c_hash": "bad"},
    ],
)
def test_signed_but_invalid_claims_are_denied(signing_key: rsa.RSAPrivateKey, patch: dict[str, Any]) -> None:
    transport = Transport(signing_key, payload={**claims(), **patch})
    with pytest.raises(OidcVerificationError):
        verify(transport)


def test_wrong_signer_unknown_key_and_duplicate_kids_are_denied(signing_key: rsa.RSAPrivateKey) -> None:
    different = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    transport = Transport(signing_key)
    transport.response["id_token"] = jwt.encode(claims(), different, algorithm="RS256", headers={"kid": "current"})
    with pytest.raises(OidcVerificationError):
        verify(transport)
    transport = Transport(signing_key)
    transport.keys["keys"][0]["kid"] = "rotated-away"
    with pytest.raises(OidcVerificationError):
        verify(transport)
    transport = Transport(signing_key)
    transport.keys["keys"].append(copy.deepcopy(transport.keys["keys"][0]))
    with pytest.raises(OidcVerificationError):
        verify(transport)


@pytest.mark.parametrize(
    "header",
    [{"alg": "HS256"}, {"alg": "none"}, {"typ": "at+jwt"}, {"jku": "https://other.example"}, {"crit": ["custom"]}],
)
def test_untrusted_algorithm_and_key_location_never_fetch_keys(
    signing_key: rsa.RSAPrivateKey, header: dict[str, Any]
) -> None:
    transport = Transport(signing_key)
    original = {"alg": "RS256", "kid": "current", "typ": "JWT", **header}
    encoded = base64.urlsafe_b64encode(json.dumps(original).encode()).rstrip(b"=").decode()
    transport.response["id_token"] = encoded + "." + transport.response["id_token"].split(".", 1)[1]
    with pytest.raises(OidcVerificationError):
        verify(transport)
    assert not transport.gets


def test_signed_duplicate_claims_are_not_silently_accepted(signing_key: rsa.RSAPrivateKey) -> None:
    transport = Transport(signing_key)
    header = base64.urlsafe_b64encode(b'{"alg":"RS256","kid":"current"}').rstrip(b"=")
    raw = json.dumps(claims())[:-1] + ',"aud":"pulseiq"}'
    payload = base64.urlsafe_b64encode(raw.encode()).rstrip(b"=")
    signed = header + b"." + payload
    signature = signing_key.sign(signed, padding.PKCS1v15(), hashes.SHA256())
    transport.response["id_token"] = (signed + b"." + base64.urlsafe_b64encode(signature).rstrip(b"=")).decode()
    with pytest.raises(OidcVerificationError):
        verify(transport)


def test_valid_multiple_audiences_binding_hashes_and_explicit_mfa_alias(signing_key: rsa.RSAPrivateKey) -> None:
    data = {**claims(), "aud": ["pulseiq", "other"], "azp": "pulseiq", "amr": ["pwd", "approved-marker", "mfa"]}
    for field, value in [("at_hash", ACCESS), ("c_hash", CODE)]:
        data[field] = base64.urlsafe_b64encode(hashlib.sha256(value.encode()).digest()[:16]).rstrip(b"=").decode()
    transport = Transport(signing_key, payload=data)
    result = Rs256OidcTokenVerifier(
        POLICY, transport, mfa_amr_values=frozenset({"approved-marker"})
    ).exchange_and_verify(
        authorization_code=CODE, code_verifier=VERIFIER, redirect_uri=POLICY.redirect_uri, expected_nonce=NONCE, now=NOW
    )
    assert "mfa" in result.authentication_methods


@pytest.mark.parametrize(
    "patch",
    [{"access_token": None}, {"token_type": "MAC"}, {"id_token": "not.jwt"}, {"error": "private-provider-error"}],
)
def test_invalid_token_response_is_safe(signing_key: rsa.RSAPrivateKey, patch: dict[str, Any]) -> None:
    transport = Transport(signing_key)
    transport.response.update(patch)
    with pytest.raises(OidcVerificationError) as error:
        verify(transport)
    assert "private" not in str(error.value) and CODE not in str(error.value)


def test_https_transport_denies_unconfigured_endpoints_without_connecting() -> None:
    transport = OidcHttpsTransport(POLICY)
    with pytest.raises(OidcVerificationError):
        transport.get_json("https://other.example/jwks")
    with pytest.raises(OidcVerificationError):
        transport.post_form("https://other.example/token", {})


@pytest.mark.parametrize(
    "status,headers,body,allowed",
    [
        (200, {"Content-Type": "application/json"}, b'{"keys":[]}', True),
        (302, {"Content-Type": "application/json", "Location": "https://other.example"}, b"{}", False),
        (200, {"Content-Type": "text/html"}, b"{}", False),
        (200, {"Content-Type": "application/json", "Content-Encoding": "gzip"}, b"{}", False),
        (200, {"Content-Type": "application/json", "Content-Length": "131073"}, b"{}", False),
        (200, {"Content-Type": "application/json", "Content-Length": "invalid"}, b"{}", False),
        (200, {"Content-Type": "application/json"}, b'{"keys":[],"keys":[]}', False),
        (200, {"Content-Type": "application/json"}, b"[]", False),
        (200, {"Content-Type": "application/json"}, b"x" * 131073, False),
    ],
    ids=[
        "success",
        "redirect",
        "html",
        "compressed",
        "length-limit",
        "invalid-length",
        "duplicates",
        "list",
        "body-limit",
    ],
)
def test_transport_tls_limits_and_redirect_denial(
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    headers: dict[str, str],
    body: bytes,
    allowed: bool,
) -> None:
    import ssl

    from pulseiq.identity import oidc_verifier

    captured: dict[str, Any] = {}

    class Response:
        def __init__(self) -> None:
            self.status = status

        def getheader(self, name: str, default: str | None = None) -> str | None:
            return headers.get(name, default)

        def read(self, limit: int) -> bytes:
            assert limit == 131073
            return body

    class Connection:
        def request(self, method: str, path: str, **kwargs: Any) -> None:
            captured.update(method=method, path=path, **kwargs)

        def getresponse(self) -> Response:
            return Response()

        def close(self) -> None:
            captured["closed"] = True

    def connect(host: str, port: int, **kwargs: Any) -> Connection:
        context = kwargs["context"]
        assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
        assert host == "identity.example.com" and port == 443 and kwargs["timeout"] == 5
        return Connection()

    monkeypatch.setattr(oidc_verifier.http.client, "HTTPSConnection", connect)
    transport = OidcHttpsTransport(POLICY)
    if allowed:
        assert transport.post_form(POLICY.token_endpoint, {"code": "one use code"}) == {"keys": []}
        assert captured["method"] == "POST" and captured["path"] == "/token"
        assert captured["body"] == b"code=one+use+code"
        assert captured["headers"]["Accept-Encoding"] == "identity"
    else:
        with pytest.raises(OidcVerificationError):
            transport.get_json(POLICY.jwks_uri)
    assert captured["closed"]


def test_rotation_uses_current_jwks_and_rejects_private_or_encryption_keys(signing_key: rsa.RSAPrivateKey) -> None:
    transport = Transport(signing_key)
    verify(transport)
    for patch in [{"d": "private"}, {"use": "enc"}, {"key_ops": ["sign"]}, {"alg": "HS256"}]:
        original = copy.deepcopy(transport.keys)
        transport.keys["keys"][0].update(patch)
        with pytest.raises(OidcVerificationError):
            verify(transport)
        transport.keys = original
    assert len(transport.gets) == 5
