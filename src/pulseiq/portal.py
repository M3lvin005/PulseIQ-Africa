"""Compose the protected portal routes; deployment owns shared resource lifetime."""

from starlette.applications import Starlette


def create_portal_application(
    *,
    auth: Starlette,
    workspaces: Starlette,
    quality: Starlette,
    cases: Starlette | None = None,
    activation: Starlette | None = None,
    outcomes: Starlette | None = None,
    analysis: Starlette | None = None,
    logout: Starlette | None = None,
    intake: Starlette | None = None,
    reports: Starlette | None = None,
    recurring: Starlette | None = None,
) -> Starlette:
    """Use components built from the same session codec and trusted configuration.

    These components have no resource-owning lifespan hooks. The production host
    must own pool/client startup/shutdown and enforce the configuration gate.
    The demo Streamlit app is not a fallback for any protected route.
    """
    return Starlette(
        debug=False,
        routes=[
            *auth.routes,
            *workspaces.routes,
            *(logout.routes if logout else []),
            *(intake.routes if intake else []),
            *(reports.routes if reports else []),
            *(recurring.routes if recurring else []),
            *(outcomes.routes if outcomes else []),
            *(cases.routes if cases else []),
            *(activation.routes if activation else []),
            *(analysis.routes if analysis else []),
            *quality.routes,
        ],
    )
