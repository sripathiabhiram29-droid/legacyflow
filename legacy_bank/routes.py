"""HTTP routes for both LegacyCore tenant variants."""

from time import sleep
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.config import BASE_DIR, settings
from legacy_bank.models import Member, find_member
from legacy_bank.scenarios import (
    SCENARIO_OPTIONS,
    Scenario,
    parse_scenario,
    scenario_option,
)
from legacy_bank.tenant_config import TenantConfig, get_tenant


router = APIRouter()
templates = Jinja2Templates(directory=BASE_DIR / "legacy_bank" / "templates")


def _tenant_or_404(tenant_slug: str) -> TenantConfig:
    tenant = get_tenant(tenant_slug)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Unknown LegacyCore tenant")
    return tenant


def _scenario_or_400(raw_scenario: str) -> Scenario:
    scenario = parse_scenario(raw_scenario)
    if scenario is None:
        allowed = ", ".join(item.value for item in Scenario)
        raise HTTPException(
            status_code=400,
            detail=f"Unknown scenario. Expected one of: {allowed}",
        )
    return scenario


def _member_or_404(member_id: str) -> Member:
    member = find_member(member_id)
    if member is None:
        raise HTTPException(status_code=404, detail="Unknown fictional member")
    return member


def _template_context(
    request: Request,
    tenant: TenantConfig,
    scenario: Scenario,
    section: str,
    **values: Any,
) -> dict[str, Any]:
    return {
        "request": request,
        "tenant": tenant,
        "scenario": scenario,
        "scenario_details": scenario_option(scenario),
        "scenario_options": SCENARIO_OPTIONS,
        "section": section,
        **values,
    }


@router.get("/{tenant_slug}/", response_class=HTMLResponse, name="tenant_home")
def home(
    request: Request,
    tenant_slug: str,
    scenario: str = Query(Scenario.NORMAL.value),
) -> HTMLResponse:
    tenant = _tenant_or_404(tenant_slug)
    active_scenario = _scenario_or_400(scenario)
    return templates.TemplateResponse(
        request=request,
        name="home.html",
        context=_template_context(
            request,
            tenant,
            active_scenario,
            section="home",
        ),
    )


@router.get("/{tenant_slug}/search", response_class=HTMLResponse, name="member_search")
def member_search(
    request: Request,
    tenant_slug: str,
    scenario: str = Query(Scenario.NORMAL.value),
    member_id: str | None = Query(default=None),
) -> HTMLResponse:
    tenant = _tenant_or_404(tenant_slug)
    active_scenario = _scenario_or_400(scenario)
    search_value = member_id.strip() if member_id is not None else ""
    if member_id is not None:
        member = find_member(search_value)
        if active_scenario == Scenario.MEMBER_NOT_FOUND or member is None:
            return templates.TemplateResponse(
                request=request,
                name="member_search.html",
                context=_template_context(
                    request,
                    tenant,
                    active_scenario,
                    section="search",
                    search_value=search_value,
                    search_error=(
                        f"{tenant.person_label} not found. Verify the "
                        f"{tenant.identifier_label} and try again."
                    ),
                ),
            )
        return RedirectResponse(
            url=(
                f"/{tenant.slug}/members/{member.member_id}"
                f"?scenario={active_scenario.value}"
            ),
            status_code=303,
        )

    return templates.TemplateResponse(
        request=request,
        name="member_search.html",
        context=_template_context(
            request,
            tenant,
            active_scenario,
            section="search",
            search_value="",
            search_error=None,
        ),
    )


@router.get(
    "/{tenant_slug}/members/{member_id}",
    response_class=HTMLResponse,
    name="member_detail",
)
def member_detail(
    request: Request,
    tenant_slug: str,
    member_id: str,
    scenario: str = Query(Scenario.NORMAL.value),
) -> HTMLResponse:
    tenant = _tenant_or_404(tenant_slug)
    active_scenario = _scenario_or_400(scenario)
    member = _member_or_404(member_id)
    return templates.TemplateResponse(
        request=request,
        name="member_detail.html",
        context=_template_context(
            request,
            tenant,
            active_scenario,
            section="detail",
            member=member,
        ),
    )


@router.get(
    "/{tenant_slug}/members/{member_id}/accounts",
    response_class=HTMLResponse,
    name="accounts",
)
def accounts(
    request: Request,
    tenant_slug: str,
    member_id: str,
    scenario: str = Query(Scenario.NORMAL.value),
    human_action: str | None = Query(default=None),
) -> HTMLResponse:
    tenant = _tenant_or_404(tenant_slug)
    active_scenario = _scenario_or_400(scenario)
    member = _member_or_404(member_id)

    if active_scenario == Scenario.SLOW_LOAD:
        sleep(settings.slow_load_seconds)

    if active_scenario == Scenario.SESSION_EXPIRED:
        return templates.TemplateResponse(
            request=request,
            name="error.html",
            context=_template_context(
                request,
                tenant,
                active_scenario,
                section="error",
                state_code="SESSION-EXPIRED",
                state_title="Session Expired",
                state_message=(
                    "Your LegacyCore session has expired. No account information "
                    "was changed. Return to the beginning to start again."
                ),
                return_url=f"/{tenant.slug}/?scenario={active_scenario.value}",
                return_label="Return to Start",
            ),
        )

    if active_scenario == Scenario.PERMISSION_DENIED:
        return templates.TemplateResponse(
            request=request,
            name="error.html",
            status_code=403,
            context=_template_context(
                request,
                tenant,
                active_scenario,
                section="error",
                state_code="ACCESS-403",
                state_title="Permission Denied",
                state_message=(
                    "Your current operator role cannot access savings data. "
                    "No account information was changed."
                ),
                return_url=(
                    f"/{tenant.slug}/members/{member.member_id}"
                    f"?scenario={active_scenario.value}"
                ),
                return_label=f"Return to {tenant.person_label} Detail",
            ),
        )

    return templates.TemplateResponse(
        request=request,
        name="accounts.html",
        context=_template_context(
            request,
            tenant,
            active_scenario,
            section="accounts",
            member=member,
            show_unexpected_dialog=(active_scenario == Scenario.UNEXPECTED_DIALOG),
            human_action_completed=(
                active_scenario == Scenario.RISKY_CONFIRMATION
                and human_action == "completed"
            ),
        ),
    )


@router.get(
    "/{tenant_slug}/members/{member_id}/accounts/savings",
    response_class=HTMLResponse,
    name="savings_detail",
)
def savings_detail(
    request: Request,
    tenant_slug: str,
    member_id: str,
    scenario: str = Query(Scenario.NORMAL.value),
) -> HTMLResponse:
    tenant = _tenant_or_404(tenant_slug)
    active_scenario = _scenario_or_400(scenario)
    member = _member_or_404(member_id)

    if active_scenario == Scenario.PERMISSION_DENIED:
        return templates.TemplateResponse(
            request=request,
            name="error.html",
            status_code=403,
            context=_template_context(
                request,
                tenant,
                active_scenario,
                section="error",
                state_code="ACCESS-403",
                state_title="Permission Denied",
                state_message=(
                    f"Your current operator role cannot view {tenant.savings_label} "
                    "details. Contact a supervisor if access is required."
                ),
                return_url=(
                    f"/{tenant.slug}/members/{member.member_id}/accounts"
                    f"?scenario={active_scenario.value}"
                ),
                return_label=f"Return to {tenant.accounts_label}",
            ),
        )

    return templates.TemplateResponse(
        request=request,
        name="savings_detail.html",
        context=_template_context(
            request,
            tenant,
            active_scenario,
            section="accounts",
            member=member,
            show_risky_action=(active_scenario == Scenario.RISKY_CONFIRMATION),
        ),
    )


@router.get(
    "/{tenant_slug}/members/{member_id}/accounts/savings/maintenance",
    response_class=HTMLResponse,
    name="savings_maintenance",
)
def savings_maintenance(
    request: Request,
    tenant_slug: str,
    member_id: str,
    scenario: str = Query(Scenario.NORMAL.value),
) -> HTMLResponse:
    tenant = _tenant_or_404(tenant_slug)
    active_scenario = _scenario_or_400(scenario)
    member = _member_or_404(member_id)

    if active_scenario != Scenario.RISKY_CONFIRMATION:
        raise HTTPException(
            status_code=404,
            detail="Mock maintenance review is only available in risky_confirmation",
        )

    return templates.TemplateResponse(
        request=request,
        name="confirmation.html",
        context=_template_context(
            request,
            tenant,
            active_scenario,
            section="accounts",
            member=member,
        ),
    )
