# Browser-bound sign-in flow

Status: HTTP composition, durable login store and RS256 token-verification adapter implemented, 2026-11-03. Managed-provider acceptance, production host/pools and workspace entry remain open.

## Implemented boundaries

`create_auth_application` serves three fixed paths at the application origin. It accepts explicit login service, provider policy, signing key codec, rate service, security policy and clock. It creates no providers, credentials, default keys or fallback repositories.

| Route | Behaviour |
|---|---|
| GET `/auth/sign-in` | Safe entry form, no query-driven return target. |
| POST `/auth/login` | Exact configured Origin required; contradictory Fetch Metadata and duplicate security headers denied. Rate-limit by authoritative client address. Start the one-time server transaction and redirect only to the configured authorization endpoint/client/callback. |
| GET `/auth/callback` | Bound state cookie required before provider exchange; exact issuer if supplied; duplicate/unknown/oversized parameters denied. Valid success commits through the login service, issues its secure session cookie and redirects to fixed `/workspace`. Bound provider denial consumes the transaction and records a generic failure reason without retaining provider error text. |

The `__Host-pulseiq_login` cookie contains an HMAC-protected state digest and bounded expiry. It is Secure, HttpOnly, host-only, Path=/ and SameSite=Lax so a top-level provider GET callback can carry it. Server transaction consumption remains authoritative for one-time use. The session cookie retains its separate Strict policy. Use an independent signing key; key provisioning/rotation belongs to the host configuration. Starting another sign-in replaces the browser's prior binding; only the latest attempt can complete in that browser.

No submitted return URL is followed. Authentication responses carry no-store, no-referrer, CSP and security headers, with a server-generated request reference and generic errors. The adapter does not read forwarded-address headers. The deployed host must establish an explicit trusted-proxy/client-address boundary, suppress callback query strings in access/proxy logs and apply HTTP request limits. Authorization codes, state and provider error descriptions must never be logged.

The authorization request uses code/S256 PKCE, nonce, explicit query response mode and the configured maximum authentication age. The service rechecks the clock after provider exchange: crossing transaction expiry cannot create a session, even when the exchange started within the validity window. Expiry failure is recorded at the time the transaction ceased to be valid.

## Verification

The HTTP, identity and verifier cases are included in the full suite. Callback checks cover missing, altered, expired, duplicate and other-flow binding cookies; issuer mismatch; unknown and repeated parameters; same-origin start enforcement; replay; request rate limit; dependency failure; provider denial; secret-safe responses and slow verification crossing expiry. Rejected bindings never reach token verification. Existing PostgreSQL integration verifies one-time atomic session/event creation and current session visibility under the tenant role.

The complete local suite with disposable PostgreSQL 18.6 passes **556 tests**, with **3 Redis/S3-dependent skips** and **91.75% branch-aware coverage**. Log: `output/verification/oidc_verifier_full_2026-11-03.log`. Strict mypy passes 81 source files, Ruff and formatting pass. The isolated cluster was stopped and temporary credentials removed.

## Open acceptance

Generated RSA keys now exercise actual signature verification through the callback and authoritative session boundary. Network responses are test stand-ins; no managed-provider or real network/TLS acceptance is claimed. Configure and accept the provider’s registered client authentication method and explicit MFA markers. Compose dedicated authentication and tenant pools, shared rate storage and startup validation. Implement expired pending-secret cleanup, retention/export, logout and the protected workspace selector at `/workspace`, then wire quality review navigation. Browser acceptance must cover real provider redirects, cookie behaviour, recovery, accessibility and the intended deployment proxy. These routes alone do not satisfy the pilot journey.

## Primary references

- [OAuth 2.0 Security Best Current Practice, RFC 9700](https://www.rfc-editor.org/rfc/rfc9700.html): one-time state bound to the initiating browser, redirect restrictions and code-flow protection.
- [OpenID Connect Core 1.0, authentication request](https://openid.net/specs/openid-connect-core-1_0.html#AuthRequest): maximum authentication age and related authentication-time claims.


## RS256 provider adapter — 2026-11-03

`identity/oidc_verifier.py` implements `Rs256OidcTokenVerifier` and `OidcHttpsTransport`. Construct them with the exact configured provider policy. The HTTPS transport permits only that policy’s token endpoint and JWKS URI, uses certificate/hostname verification, bypasses environment proxies, follows no redirects, requests uncompressed JSON and limits responses to 128 KiB. Socket operations have a five-second timeout; this is not an absolute end-to-end deadline across DNS, headers and slow reads. Production host/network deadline and capacity acceptance remain required.

The verifier exchanges the authorization code with its exact redirect URI and PKCE verifier. It supports registered public clients or explicit `client_secret_post`; `client_secret_basic`, private-key client authentication and non-RS256 algorithms are not implemented. Do not select an incompatible provider registration or silently fall back to another authentication method. The client secret is held in memory, never in a URL or a returned identity.

ID tokens must have a unique bounded key ID, RS256 signature and a matching public RSA key of 2048–8192 bits. Only the configured JWKS endpoint is queried, fresh on each exchange. Token-supplied key URLs/embedded keys, critical signing extensions, duplicate key IDs, private keys, encryption keys and unsupported algorithms fail closed. Duplicate token/response JSON fields are rejected. No unsigned-claims path can produce `OidcVerifiedIdentity`.

Required claims include exact issuer, subject, audience, expiry, issued time, authentication time, nonce and authentication methods. Signature/issuer/audience validation uses PyJWT with a fixed algorithm; strict integer NumericDate checks use the injected clock. Multi-audience tokens require the configured authorized party; any supplied authorized party must match. Authentication time must meet the maximum age, and expiry is not waived. Nonce and supplied access-token/code hashes are verified. Token/response sizes are bounded.

MFA markers must be configured explicitly from the selected provider’s claim contract. The adapter does not infer MFA from password/OTP combinations or arbitrary ACR strings. Verified provider markers normalize to the application’s `mfa` method. Managed MFA-policy/claim acceptance is still required.

The dependency is locked to PyJWT 2.15.1 with cryptography 50.0.2. Transport tests inspect the TLS context, endpoint restriction, no-redirect policy, compression refusal, response bounds and duplicate JSON rejection; cryptographic tests use generated keys. Deployment must additionally exercise a real managed provider, rotation/outage behaviour, proxy/logging policy, overall request deadlines and session recovery.

References: [PyJWT API and algorithm guidance](https://pyjwt.readthedocs.io/en/stable/api.html), [Python HTTPSConnection TLS behaviour](https://docs.python.org/3.12/library/http.client.html#http.client.HTTPSConnection), and [OpenID Connect ID-token validation](https://openid.net/specs/openid-connect-core-1_0.html#IDTokenValidation).
