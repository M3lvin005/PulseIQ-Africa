"""Allowlisted HTTPS OIDC exchange and RS256 ID-token verification."""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import re
import ssl
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import urlencode, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from .oidc import OidcProviderPolicy, OidcVerificationError, OidcVerifiedIdentity


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("Duplicate identity response field.")
        result[name] = value
    return result


class OidcJsonTransport(Protocol):
    def get_json(self, url: str) -> dict[str, Any]: ...

    def post_form(self, url: str, fields: dict[str, str]) -> dict[str, Any]: ...


class OidcHttpsTransport:
    """TLS-verified direct requests; no redirects, proxies or response decompression.

    Five-second socket operation timeout and a 128 KiB response bound. The host
    still owns an overall request deadline and outbound network policy.
    """

    def __init__(self, policy: OidcProviderPolicy) -> None:
        self._get = policy.jwks_uri
        self._post = policy.token_endpoint

    def get_json(self, url: str) -> dict[str, Any]:
        if url != self._get:
            raise OidcVerificationError()
        return self._request(url, "GET", None)

    def post_form(self, url: str, fields: dict[str, str]) -> dict[str, Any]:
        if url != self._post:
            raise OidcVerificationError()
        return self._request(url, "POST", urlencode(fields).encode("ascii"))

    @staticmethod
    def _request(url: str, method: str, body: bytes | None) -> dict[str, Any]:
        parsed = urlsplit(url)
        connection = http.client.HTTPSConnection(
            str(parsed.hostname), parsed.port or 443, timeout=5, context=ssl.create_default_context()
        )
        try:
            headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
            if body is not None:
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            connection.request(method, parsed.path or "/", body=body, headers=headers)
            response = connection.getresponse()
            content_type = (response.getheader("Content-Type") or "").split(";", 1)[0].strip().lower()
            length = response.getheader("Content-Length")
            if (
                response.status != 200
                or content_type not in {"application/json", "application/jwk-set+json"}
                or response.getheader("Content-Encoding", "identity").lower() != "identity"
                or (length is not None and (not length.isdigit() or int(length) > 131072))
            ):
                raise ValueError("Identity response was rejected.")
            payload = response.read(131073)
            if len(payload) > 131072:
                raise ValueError("Identity response exceeded its bound.")
            result = json.loads(payload, object_pairs_hook=_object)
            if not isinstance(result, dict):
                raise ValueError("Identity response must be an object.")
            return result
        except (OSError, http.client.HTTPException, ValueError, UnicodeError) as exc:
            raise OidcVerificationError("provider_transport_failed") from exc
        finally:
            connection.close()


class Rs256OidcTokenVerifier:
    """Code + S256 PKCE exchange, public-client or explicit client_secret_post.

    MFA markers are explicitly configured from the selected provider's verified
    AMR contract. No password/OTP-count or ACR heuristic grants MFA. Only RS256
    is supported. JWKS is fetched fresh; redirects and token-supplied key URLs
    are not used. A real managed-provider acceptance test is still required.
    """

    def __init__(
        self,
        policy: OidcProviderPolicy,
        transport: OidcJsonTransport,
        *,
        mfa_amr_values: frozenset[str],
        client_secret: str | None = None,
    ) -> None:
        if not mfa_amr_values or any(not re.fullmatch(r"[a-z0-9:_-]{1,32}", value) for value in mfa_amr_values):
            raise ValueError("Provider MFA marker policy must be explicit.")
        if client_secret is not None and (not client_secret or len(client_secret) > 4096):
            raise ValueError("Invalid provider client secret.")
        self._policy, self._transport = policy, transport
        self._mfa = mfa_amr_values
        self._client_secret = client_secret

    def exchange_and_verify(
        self,
        *,
        authorization_code: str,
        code_verifier: str,
        redirect_uri: str,
        expected_nonce: str,
        now: datetime,
    ) -> OidcVerifiedIdentity:
        try:
            if (
                not 1 <= len(authorization_code) <= 4096
                or not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", code_verifier)
                or redirect_uri != self._policy.redirect_uri
                or not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", expected_nonce)
                or now.tzinfo is None
            ):
                raise ValueError("Invalid exchange context.")
            fields = {
                "grant_type": "authorization_code",
                "code": authorization_code,
                "code_verifier": code_verifier,
                "client_id": self._policy.client_id,
                "redirect_uri": redirect_uri,
            }
            if self._client_secret is not None:
                fields["client_secret"] = self._client_secret
            response = self._transport.post_form(self._policy.token_endpoint, fields)
            token = response.get("id_token")
            access = response.get("access_token")
            if (
                "error" in response
                or not isinstance(token, str)
                or len(token) > 16384
                or not isinstance(access, str)
                or not 1 <= len(access) <= 16384
                or not isinstance(response.get("token_type"), str)
                or response["token_type"].lower() != "bearer"
            ):
                raise ValueError("Invalid token response.")
            header, untrusted = self._parts(token)
            if (
                header.get("alg") != "RS256"
                or header.get("typ", "JWT") != "JWT"
                or any(key in header for key in ("crit", "b64", "jku", "x5u", "jwk"))
                or not isinstance(header.get("kid"), str)
                or not 1 <= len(header["kid"]) <= 128
            ):
                raise ValueError("Unsupported signing header.")
            keys = self._transport.get_json(self._policy.jwks_uri).get("keys")
            if not isinstance(keys, list) or not 1 <= len(keys) <= 32 or any(not isinstance(key, dict) for key in keys):
                raise ValueError("Invalid signing keys.")
            matches = [key for key in keys if key.get("kid") == header["kid"]]
            if len(matches) != 1:
                raise ValueError("Signing key is unavailable or ambiguous.")
            key = matches[0]
            if (
                key.get("kty") != "RSA"
                or key.get("alg", "RS256") != "RS256"
                or key.get("use", "sig") != "sig"
                or key.get("key_ops", ["verify"]) != ["verify"]
                or any(name in key for name in ("d", "p", "q", "dp", "dq", "qi", "oth"))
                or not isinstance(key.get("n"), str)
                or not 300 <= len(key["n"]) <= 1400
            ):
                raise ValueError("Unsupported signing key.")
            public = jwt.PyJWK.from_dict(key, algorithm="RS256")
            if not isinstance(public.key, rsa.RSAPublicKey) or not 2048 <= public.key.key_size <= 8192:
                raise ValueError("Unsupported RSA key size.")
            # Signature/issuer/audience checks are library-owned. Strict NumericDate
            # checks below use the injected clock rather than the process wall clock.
            claims = jwt.decode(
                token,
                public,
                algorithms=["RS256"],
                audience=self._policy.client_id,
                issuer=self._policy.issuer,
                options={
                    "require": ["iss", "sub", "aud", "exp", "iat", "auth_time", "nonce", "amr"],
                    "verify_exp": False,
                    "verify_iat": False,
                    "verify_nbf": False,
                },
            )
            if claims != untrusted:
                raise ValueError("Ambiguous token claims.")
            return self._identity(claims, expected_nonce, now, authorization_code, access)
        except (jwt.PyJWTError, ValueError, TypeError, KeyError, UnicodeError, OverflowError) as exc:
            raise OidcVerificationError("provider_token_invalid") from exc

    @staticmethod
    def _parts(token: str) -> tuple[dict[str, Any], dict[str, Any]]:
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError("Invalid signed token.")
        decoded = []
        for part in parts[:2]:
            if not re.fullmatch(r"[A-Za-z0-9_-]+", part):
                raise ValueError("Invalid signed token encoding.")
            value = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)), object_pairs_hook=_object)
            if not isinstance(value, dict):
                raise ValueError("Invalid signed token object.")
            decoded.append(value)
        return decoded[0], decoded[1]

    def _identity(
        self,
        claims: dict[str, Any],
        nonce: str,
        now: datetime,
        code: str,
        access: str,
    ) -> OidcVerifiedIdentity:
        for name in ("exp", "iat", "auth_time", "nbf"):
            if name in claims and (type(claims[name]) is not int or not 0 <= claims[name] <= 253402300799):
                raise ValueError("Invalid numeric date claim.")
        timestamp = now.timestamp()
        if (
            claims["exp"] <= timestamp
            or claims["iat"] > timestamp + 30
            or claims["auth_time"] > timestamp + 30
            or claims["auth_time"] > claims["iat"] + 30
            or timestamp - claims["auth_time"] > self._policy.maximum_auth_age.total_seconds()
            or claims.get("nbf", 0) > timestamp + 30
            or claims["iat"] >= claims["exp"]
        ):
            raise ValueError("Token time policy was not met.")
        audience = claims["aud"]
        if isinstance(audience, str):
            audience = [audience]
        if (
            not isinstance(audience, list)
            or not 1 <= len(audience) <= 10
            or any(not isinstance(value, str) or not 1 <= len(value) <= 256 for value in audience)
            or len(set(audience)) != len(audience)
            or claims.get("azp", self._policy.client_id if len(audience) == 1 else None) != self._policy.client_id
        ):
            raise ValueError("Authorized party was not met.")
        if not isinstance(claims["nonce"], str) or not hmac.compare_digest(claims["nonce"], nonce):
            raise ValueError("Nonce was not met.")
        methods = claims["amr"]
        if not isinstance(methods, list) or any(not isinstance(value, str) for value in methods):
            raise ValueError("Invalid authentication method claim.")
        methods = list(dict.fromkeys(methods))
        verified_mfa = bool(self._mfa.intersection(methods))
        methods = [method for method in methods if method != "mfa"]
        if verified_mfa:
            methods.append("mfa")
        if self._policy.require_mfa and "mfa" not in methods:
            raise ValueError("Required MFA was not met.")
        for name, value in (("at_hash", access), ("c_hash", code)):
            if name in claims:
                expected = (
                    base64.urlsafe_b64encode(hashlib.sha256(value.encode("ascii")).digest()[:16]).rstrip(b"=").decode()
                )
                if not isinstance(claims[name], str) or not hmac.compare_digest(claims[name], expected):
                    raise ValueError("Token binding hash was not met.")
        return OidcVerifiedIdentity(
            claims["iss"],
            claims["sub"],
            tuple(audience),
            claims["nonce"],
            datetime.fromtimestamp(claims["auth_time"], UTC),
            datetime.fromtimestamp(claims["exp"], UTC),
            tuple(methods),
        )
