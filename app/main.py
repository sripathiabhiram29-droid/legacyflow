"""ASGI entry point for LegacyFlow."""

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.config import BASE_DIR, settings
from legacy_bank.routes import router as legacy_bank_router


app = FastAPI(title=settings.application_name)
app.mount(
    "/static",
    StaticFiles(directory=BASE_DIR / "legacy_bank" / "static"),
    name="static",
)
app.include_router(legacy_bank_router)


@app.get("/", include_in_schema=False)
def application_root() -> RedirectResponse:
    return RedirectResponse(url="/riverbank/", status_code=307)

