from fastapi.testclient import TestClient
import pytest

from app.config import settings
from app.main import app


client = TestClient(app)


def test_riverbank_home_page_loads() -> None:
    response = client.get("/riverbank/")

    assert response.status_code == 200
    assert "RiverBank Credit Union" in response.text
    assert "Member Services" in response.text


def test_metro_home_page_loads() -> None:
    response = client.get("/metro/")

    assert response.status_code == 200
    assert "Metro Community Credit Union" in response.text
    assert "Customer Services" in response.text


@pytest.mark.parametrize(
    ("tenant", "member_id", "name"),
    [
        ("riverbank", "10001", "Alex Morgan"),
        ("metro", "10002", "Jordan Lee"),
    ],
)
def test_known_member_can_be_found(tenant: str, member_id: str, name: str) -> None:
    response = client.get(
        f"/{tenant}/search",
        params={"member_id": member_id, "scenario": "normal"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert name in response.text
    assert f'data-field="member-id">{member_id}' in response.text


def test_unknown_member_is_a_business_outcome() -> None:
    response = client.get(
        "/riverbank/search",
        params={"member_id": "99999", "scenario": "normal"},
    )

    assert response.status_code == 200
    assert "Member not found" in response.text
    assert "Verify the Member ID" in response.text


def test_member_not_found_scenario_overrides_known_record() -> None:
    response = client.get(
        "/metro/search",
        params={"member_id": "10001", "scenario": "member_not_found"},
    )

    assert response.status_code == 200
    assert "Customer not found" in response.text
    assert "Verify the Customer Number" in response.text


def test_permission_denied_scenario_has_explicit_application_state() -> None:
    response = client.get(
        "/riverbank/members/10001/accounts/savings",
        params={"scenario": "permission_denied"},
    )

    assert response.status_code == 403
    assert "Permission Denied" in response.text
    assert 'data-state="ACCESS-403"' in response.text

    accounts_response = client.get(
        "/riverbank/members/10001/accounts",
        params={"scenario": "permission_denied"},
    )
    assert accounts_response.status_code == 403
    assert 'data-state="ACCESS-403"' in accounts_response.text


def test_session_expired_scenario_is_reproducible() -> None:
    url = "/riverbank/members/10001/accounts?scenario=session_expired"
    first_response = client.get(url)
    second_response = client.get(url)

    assert first_response.status_code == second_response.status_code == 200
    assert 'data-state="SESSION-EXPIRED"' in first_response.text
    assert first_response.text == second_response.text


def test_tenant_terminology_differs_but_savings_behavior_matches() -> None:
    riverbank = client.get(
        "/riverbank/members/10001/accounts/savings?scenario=normal"
    )
    metro = client.get("/metro/members/10001/accounts/savings?scenario=normal")

    assert "Savings Account" in riverbank.text
    assert "Current Balance" in riverbank.text
    assert "Share Savings" in metro.text
    assert "Available Balance" in metro.text
    assert '$5,231.42' in riverbank.text
    assert '$5,231.42' in metro.text


def test_slow_load_scenario_uses_fixed_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    observed_delays: list[float] = []
    monkeypatch.setattr("legacy_bank.routes.sleep", observed_delays.append)

    response = client.get(
        "/riverbank/members/10001/accounts?scenario=slow_load"
    )

    assert response.status_code == 200
    assert observed_delays == [settings.slow_load_seconds]
    assert 2 <= settings.slow_load_seconds <= 3


def test_unexpected_dialog_is_present_at_accounts_step() -> None:
    response = client.get(
        "/riverbank/members/10001/accounts?scenario=unexpected_dialog"
    )

    assert response.status_code == 200
    assert 'id="unexpected-dialog"' in response.text
    assert 'data-scenario="unexpected_dialog"' in response.text


def test_risky_confirmation_never_executes_a_change() -> None:
    response = client.get(
        "/riverbank/members/10001/accounts/savings/maintenance"
        "?scenario=risky_confirmation"
    )

    assert response.status_code == 200
    assert "Human Review Required" in response.text
    assert "NOT EXECUTED" in response.text
    assert 'data-state="HUMAN-REVIEW-REQUIRED"' in response.text
