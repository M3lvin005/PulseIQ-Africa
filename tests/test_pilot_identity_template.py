"""Pilot sign-in must exercise real required OTP and exact browser boundaries."""

import json
from pathlib import Path
from uuid import UUID


def realm() -> dict:
    path = Path(__file__).resolve().parents[1] / "deploy/pilot/keycloak-realm.template.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_pilot_authentication_flow_has_no_password_only_or_cookie_bypass() -> None:
    config = realm()
    flow = next(item for item in config["authenticationFlows"] if item["alias"] == config["browserFlow"])
    steps = flow["authenticationExecutions"]
    assert [item["authenticator"] for item in steps] == ["auth-username-password-form", "auth-otp-form"]
    assert all(item["requirement"] == "REQUIRED" and not item["authenticatorFlow"] for item in steps)
    references = {item["alias"]: item["config"] for item in config["authenticatorConfig"]}
    assert references[steps[1]["authenticatorConfig"]]["default.reference.value"] == "otp"
    assert references[steps[1]["authenticatorConfig"]]["default.reference.maxAge"] == "600"
    assert references[steps[0]["authenticatorConfig"]]["default.reference.value"] == "pwd"
    assert config["sslRequired"] == "all" and config["registrationAllowed"] is False


def test_pilot_client_uses_real_amr_mapper_confidential_code_flow_and_exact_callback() -> None:
    config = realm()
    assert config["defaultSignatureAlgorithm"] == "RS256"
    assert len(config["clients"]) == 1
    client = config["clients"][0]
    assert client["clientId"] == "pulseiq-pilot" and client["publicClient"] is False
    assert client["standardFlowEnabled"] is True
    assert not any(
        client[name] for name in ("implicitFlowEnabled", "directAccessGrantsEnabled", "serviceAccountsEnabled")
    )
    assert client["redirectUris"] == ["https://pulseiq.localhost/auth/callback"]
    assert client["webOrigins"] == ["https://pulseiq.localhost"]
    assert client["attributes"]["pkce.code.challenge.method"] == "S256"
    assert client["attributes"]["id.token.signed.response.alg"] == "RS256"
    assert len(client["protocolMappers"]) == 1
    mapper = client["protocolMappers"][0]
    assert mapper["protocolMapper"] == "oidc-amr-mapper"
    assert mapper["config"]["id.token.claim"] == "true"
    assert client["secret"] == "__OIDC_CLIENT_SECRET__"


def test_pilot_users_have_only_generated_temporary_passwords_and_interactive_otp_enrollment() -> None:
    users = realm()["users"]
    assert [user["username"] for user in users] == ["pilot-steward", "pilot-analyst"]
    assert [str(UUID(user["id"])) for user in users] == [str(UUID(int=1001)), str(UUID(int=1002))]
    assert [user["credentials"][0]["value"] for user in users] == ["__STEWARD_PASSWORD__", "__ANALYST_PASSWORD__"]
    for user in users:
        assert set(user["requiredActions"]) == {"UPDATE_PASSWORD", "CONFIGURE_TOTP"}
        assert user["credentials"][0]["temporary"] is True
        assert [credential["type"] for credential in user["credentials"]] == ["password"]
        assert not user.get("realmRoles") and not user.get("clientRoles")
