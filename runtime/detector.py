"""Central deterministic mapping from SurfaceObservation to runtime signals."""

from pydantic import BaseModel, ConfigDict, Field

from runtime.models import (
    RuntimeClassification,
    RuntimeSignal,
    RuntimeStateCode,
)
from surface.models import SurfaceObservation


class RuntimeSignature(BaseModel):
    """Exact application-state or dialog signature for one known condition."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: RuntimeStateCode
    classification: RuntimeClassification
    message: str = Field(min_length=1, max_length=500)
    application_state_codes: tuple[str, ...] = ()
    dialog_names: tuple[str, ...] = ()


DEFAULT_RUNTIME_SIGNATURES: tuple[RuntimeSignature, ...] = (
    RuntimeSignature(
        code=RuntimeStateCode.MEMBER_NOT_FOUND,
        classification=RuntimeClassification.BUSINESS_OUTCOME,
        message="No member exists for the supplied identifier.",
        application_state_codes=("MEMBER-NOT-FOUND",),
    ),
    RuntimeSignature(
        code=RuntimeStateCode.PERMISSION_DENIED,
        classification=RuntimeClassification.BUSINESS_OUTCOME,
        message="The operator is not permitted to access savings data.",
        application_state_codes=("ACCESS-403",),
    ),
    RuntimeSignature(
        code=RuntimeStateCode.SESSION_EXPIRED,
        classification=RuntimeClassification.ESCALATION_REQUIRED,
        message=(
            "The application session expired; replay will not simulate "
            "authentication or silently restart it."
        ),
        application_state_codes=("SESSION-EXPIRED",),
    ),
    RuntimeSignature(
        code=RuntimeStateCode.UNEXPECTED_DIALOG,
        classification=RuntimeClassification.ESCALATION_REQUIRED,
        message=(
            "Automation cannot safely determine whether to dismiss the dialog."
        ),
        dialog_names=("System Notice",),
    ),
)


class RuntimeStateDetector:
    """Detect only exact, reviewable signatures; never infer probabilistically."""

    def __init__(
        self,
        signatures: tuple[RuntimeSignature, ...] = DEFAULT_RUNTIME_SIGNATURES,
    ) -> None:
        self.signatures = signatures

    def detect(self, observation: SurfaceObservation) -> RuntimeSignal | None:
        for state in observation.application_states:
            for signature in self.signatures:
                if state.code in signature.application_state_codes:
                    return RuntimeSignal(
                        code=signature.code,
                        classification=signature.classification,
                        message=signature.message,
                        observed=f"application_state:{state.code}",
                        current_url=observation.url,
                    )

        visible_dialogs = [dialog for dialog in observation.dialogs if dialog.visible]
        for dialog in visible_dialogs:
            for signature in self.signatures:
                if dialog.name in signature.dialog_names:
                    return RuntimeSignal(
                        code=signature.code,
                        classification=signature.classification,
                        message=signature.message,
                        observed=f"dialog:{dialog.name or 'unnamed'}",
                        current_url=observation.url,
                    )

        if visible_dialogs:
            dialog = visible_dialogs[0]
            return RuntimeSignal(
                code=RuntimeStateCode.UNEXPECTED_DIALOG,
                classification=RuntimeClassification.ESCALATION_REQUIRED,
                message=(
                    "Automation cannot safely determine whether to dismiss "
                    "an unrecognized dialog."
                ),
                observed=f"dialog:{dialog.name or 'unnamed'}",
                current_url=observation.url,
            )
        return None
