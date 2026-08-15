# LegacyFlow

LegacyFlow begins with a small, reproducible simulation of the dated LegacyCore Banking Platform used by fictional credit-union employees. It provides two tenant variants, static member records, deterministic runtime scenarios, and a portable computer-surface abstraction that later workflow-discovery and replay components can safely use without external services or real personal data.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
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

## Surface abstraction

Higher-level automation uses the async `Surface` contract instead of calling Playwright directly. The contract exposes portable actions such as observe, navigate, click, fill, read, wait, and screenshot while the current `PlaywrightWebSurface` privately manages one live Chromium context and page.

Targets are typed, serializable locators with a deterministic primary-to-fallback order. Semantic strategies—role and accessible name, label, placeholder, and visible text—are preferred over CSS, and every successful action reports which locator resolved. A future desktop, vision, or accessibility adapter can implement the same conceptual operations without exposing browser-only objects.

Run the Stage 2 demonstration while the FastAPI application is available at port 8000:

```bash
python scripts/demo_surface.py --base-url http://127.0.0.1:8000
```

Set `LEGACYFLOW_HEADLESS=false` to watch Chromium interact with both tenants.
