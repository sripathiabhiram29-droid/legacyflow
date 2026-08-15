# LegacyFlow

LegacyFlow begins with a small, reproducible simulation of the dated LegacyCore Banking Platform used by fictional credit-union employees. This first stage provides two tenant variants, static member records, and deterministic runtime scenarios that later workflow-discovery and replay components can safely operate against without external services or real personal data.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

On Windows PowerShell, activate the environment with `.venv\Scripts\Activate.ps1` instead.

## Run

```bash
uvicorn app.main:app --reload
```

## Tenant URLs

- RiverBank Credit Union: http://127.0.0.1:8000/riverbank/
- Metro Community Credit Union: http://127.0.0.1:8000/metro/

## Test

```bash
pytest
```

## Scenario URLs

- Normal: http://127.0.0.1:8000/riverbank/?scenario=normal
- Member not found: http://127.0.0.1:8000/riverbank/search?member_id=10001&scenario=member_not_found
- Slow load: http://127.0.0.1:8000/riverbank/members/10001/accounts?scenario=slow_load
- Permission denied: http://127.0.0.1:8000/riverbank/members/10001/accounts/savings?scenario=permission_denied
- Unexpected dialog: http://127.0.0.1:8000/riverbank/members/10001/accounts?scenario=unexpected_dialog
- Session expired: http://127.0.0.1:8000/riverbank/members/10001/accounts?scenario=session_expired
- Risky confirmation: http://127.0.0.1:8000/riverbank/members/10001/accounts/savings/maintenance?scenario=risky_confirmation

The same scenario paths work under `/metro/`.

