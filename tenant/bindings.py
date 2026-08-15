"""JSON-backed binding loading."""

from pathlib import Path

from tenant.models import TenantBinding


BINDINGS_DIR = Path(__file__).resolve().parent / "bindings"


def load_tenant_binding(path: str | Path) -> TenantBinding:
    source = Path(path).expanduser().resolve()
    return TenantBinding.model_validate_json(source.read_text(encoding="utf-8"))


def load_builtin_bindings() -> tuple[TenantBinding, ...]:
    return tuple(
        load_tenant_binding(path)
        for path in sorted(BINDINGS_DIR.glob("*.json"))
    )
