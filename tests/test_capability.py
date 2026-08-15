import ast
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from capability.models import (
    ApplicationMetadata,
    CapabilityMetadata,
    DataType,
    FillStep,
    InputDefinition,
    OutputAvailableCheckpoint,
    OutputDefinition,
    RiskClass,
    TableCellTextExtraction,
)
from capability.parameterization import DiscoveredInput
from capability.recorder import (
    CapabilityRecorder,
    CapabilityRecordingError,
    discovery_result_from_transcript,
)
from capability.schema import CapabilityArtifact, capability_json_schema
from capability.serialization import (
    load_capability_artifact,
    load_discovery_transcript,
    save_capability_artifact,
)
from discovery.models import DiscoveryStatus
from scripts.build_capability import build_capability
from surface.models import LocatorBundle, LocatorStrategy, TargetLocator


PROJECT_ROOT = Path(__file__).resolve().parent.parent
TRANSCRIPT_PATH = PROJECT_ROOT / "evidence" / "stage3-discovery.jsonl"
SCREENSHOT_PATH = Path("evidence/stage3-discovery-final.png")
CAPABILITY_ID = "legacycore.member.lookup_savings_balance"


@pytest.fixture
def artifact() -> CapabilityArtifact:
    return build_capability(
        transcript_path=TRANSCRIPT_PATH,
        capability_id=CAPABILITY_ID,
        member_id="10001",
        screenshot_path=SCREENSHOT_PATH,
    )


def artifact_data(artifact: CapabilityArtifact) -> dict:
    return artifact.model_dump(mode="json")


def recording_kwargs(member_id: str = "10001") -> dict:
    return {
        "metadata": CapabilityMetadata(
            id=CAPABILITY_ID,
            name="Lookup Savings Balance",
            description="Return a member's current savings balance.",
            version="1.0.0",
            schema_version="1.0",
            status="draft",
        ),
        "application": ApplicationMetadata(
            vendor="LegacyCore",
            product="Banking Platform",
            tenant="riverbank",
            version_hint="7.4",
        ),
        "inputs": (
            DiscoveredInput(
                name="member_id",
                discovered_value=member_id,
                definition=InputDefinition(
                    type=DataType.STRING,
                    required=True,
                    description="Institution member identifier",
                ),
            ),
        ),
        "outputs": {
            "savings_balance": OutputDefinition(
                type=DataType.CURRENCY,
                required=True,
                description="Current savings account balance",
            )
        },
        "output_extractions": (
            TableCellTextExtraction(
                output="savings_balance",
                target=LocatorBundle(
                    primary=TargetLocator(
                        strategy=LocatorStrategy.CSS,
                        value=".account-table",
                    )
                ),
                row_column="Account Type",
                row_value="Savings Account",
                value_column="Current Balance",
            ),
        ),
        "success_checkpoint": OutputAvailableCheckpoint(
            output="savings_balance"
        ),
        "risk": RiskClass.READ_ONLY,
    }


def test_valid_capability_schema(artifact: CapabilityArtifact) -> None:
    validated = CapabilityArtifact.model_validate(artifact_data(artifact))
    schema = capability_json_schema()

    assert validated.id == CAPABILITY_ID
    assert schema["type"] == "object"
    assert "success_checkpoint" in schema["required"]


@pytest.mark.parametrize("version", ["1", "1.0", "v1.0.0", "01.0.0"])
def test_semantic_version_validation(
    artifact: CapabilityArtifact,
    version: str,
) -> None:
    data = artifact_data(artifact)
    data["version"] = version

    with pytest.raises(ValidationError):
        CapabilityArtifact.model_validate(data)


def test_required_input_contract(artifact: CapabilityArtifact) -> None:
    assert artifact.inputs["member_id"].required is True
    assert artifact.inputs["member_id"].type == DataType.STRING

    data = artifact_data(artifact)
    data["inputs"]["member_id"]["required"] = False
    with pytest.raises(ValidationError, match="at least one required input"):
        CapabilityArtifact.model_validate(data)


def test_undeclared_parameter_reference_is_rejected(
    artifact: CapabilityArtifact,
) -> None:
    data = artifact_data(artifact)
    fill = next(step for step in data["steps"] if step["action"] == "fill")
    fill["value"]["parameter"] = "account_type"

    with pytest.raises(ValidationError, match="undeclared inputs"):
        CapabilityArtifact.model_validate(data)


def test_output_definition_validation(artifact: CapabilityArtifact) -> None:
    data = artifact_data(artifact)
    data["outputs"] = {
        "different_output": {
            "type": "string",
            "required": True,
            "description": "Different output",
        }
    }

    with pytest.raises(ValidationError, match="undeclared outputs"):
        CapabilityArtifact.model_validate(data)


def test_locator_bundle_serialization_preserves_order(
    artifact: CapabilityArtifact,
) -> None:
    first_target = artifact.steps[0].target
    dumped = first_target.model_dump(mode="json")

    assert dumped["primary"]["strategy"] == "role"
    assert dumped["primary"]["value"] == "Member Search"
    assert dumped["fallbacks"][0]["strategy"] == "text"
    assert first_target.ordered()[0] == first_target.primary


def test_successful_discovery_converts_to_artifact(
    artifact: CapabilityArtifact,
) -> None:
    assert artifact.status.value == "draft"
    assert len(artifact.steps) == 4
    assert [step.action for step in artifact.steps] == [
        "click",
        "fill",
        "click",
        "click",
    ]


@pytest.mark.parametrize(
    "status",
    [
        DiscoveryStatus.STUCK,
        DiscoveryStatus.TIMEOUT,
        DiscoveryStatus.MODEL_FAILURE,
        DiscoveryStatus.SURFACE_FAILURE,
    ],
)
def test_failed_discovery_cannot_become_artifact(status: DiscoveryStatus) -> None:
    transcript = load_discovery_transcript(TRANSCRIPT_PATH)
    result = discovery_result_from_transcript(
        transcript,
        transcript_path="evidence/stage3-discovery.jsonl",
        goal="Lookup savings balance",
        discovery_model="gpt-5.6-terra",
    ).model_copy(update={"status": status})

    with pytest.raises(CapabilityRecordingError, match="only successful"):
        CapabilityRecorder.record(
            discovery_result=result,
            transcript=transcript,
            **recording_kwargs(),
        )


def test_member_id_becomes_typed_parameter_reference(
    artifact: CapabilityArtifact,
) -> None:
    fill = next(step for step in artifact.steps if isinstance(step, FillStep))

    assert fill.value.kind == "parameter"
    assert fill.value.parameter == "member_id"


def test_reusable_artifact_does_not_hard_code_discovered_member(
    artifact: CapabilityArtifact,
) -> None:
    assert "10001" not in artifact.model_dump_json()


def test_output_extraction_is_represented(artifact: CapabilityArtifact) -> None:
    extraction = artifact.output_extractions[0]

    assert extraction.output == "savings_balance"
    assert extraction.operation == "table_cell_text"
    assert extraction.target.primary.value == ".account-table"
    assert extraction.value_column == "Current Balance"


def test_success_checkpoint_is_represented(artifact: CapabilityArtifact) -> None:
    assert artifact.success_checkpoint.type == "output_available"
    assert artifact.success_checkpoint.output == "savings_balance"
    assert artifact.success_checkpoint.require_target_visible is True


def test_artifact_json_round_trip(
    artifact: CapabilityArtifact,
    tmp_path: Path,
) -> None:
    path = save_capability_artifact(artifact, tmp_path / "capability.json")
    loaded = load_capability_artifact(path)

    assert loaded == artifact
    assert path.read_text(encoding="utf-8").startswith("{\n  \"id\"")


def test_discovery_transcript_is_not_embedded_wholesale(
    artifact: CapabilityArtifact,
) -> None:
    serialized = artifact.model_dump_json()

    assert "stage3-discovery.jsonl" in serialized
    assert "observation_summary" not in serialized
    assert "visible_text" not in serialized
    assert "Alex Morgan" not in serialized
    assert "The accounts list visibly shows" not in serialized


def test_api_key_or_environment_secret_is_rejected(
    artifact: CapabilityArtifact,
) -> None:
    serialized = artifact.model_dump_json()
    assert "OPENAI_API_KEY" not in serialized
    assert "sk-" not in serialized

    data = artifact_data(artifact)
    data["provenance"]["discovery_target"] += (
        "&OPENAI_API_KEY=sk-test-secret-value"
    )
    with pytest.raises(ValidationError, match="secret-like value"):
        CapabilityArtifact.model_validate(data)


def test_duplicate_step_ids_are_rejected(artifact: CapabilityArtifact) -> None:
    data = artifact_data(artifact)
    data["steps"][1]["id"] = data["steps"][0]["id"]

    with pytest.raises(ValidationError, match="step IDs must be unique"):
        CapabilityArtifact.model_validate(data)


def test_risk_class_is_serialized(artifact: CapabilityArtifact) -> None:
    assert artifact.risk == RiskClass.READ_ONLY
    assert artifact_data(artifact)["risk"] == "read_only"


def test_capability_requires_a_success_checkpoint(
    artifact: CapabilityArtifact,
) -> None:
    data = artifact_data(artifact)
    del data["success_checkpoint"]

    with pytest.raises(ValidationError):
        CapabilityArtifact.model_validate(data)


def test_empty_or_unsupported_action_flow_is_rejected(
    artifact: CapabilityArtifact,
) -> None:
    empty = artifact_data(artifact)
    empty["steps"] = []
    with pytest.raises(ValidationError):
        CapabilityArtifact.model_validate(empty)

    unsupported = artifact_data(artifact)
    unsupported["steps"][0]["action"] = "shell"
    with pytest.raises(ValidationError):
        CapabilityArtifact.model_validate(unsupported)


def test_malformed_locator_bundle_is_rejected(
    artifact: CapabilityArtifact,
) -> None:
    data = artifact_data(artifact)
    data["steps"][0]["target"]["primary"] = {
        "strategy": "role",
        "value": "Member Search",
        "role": None,
        "exact": True,
    }

    with pytest.raises(ValidationError):
        CapabilityArtifact.model_validate(data)


def test_capability_package_respects_dependency_boundary() -> None:
    imported_roots: set[str] = set()
    for path in sorted((PROJECT_ROOT / "capability").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_roots.update(
                    alias.name.split(".")[0] for alias in node.names
                )
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported_roots.add(node.module.split(".")[0])

    assert "playwright" not in imported_roots
    assert "openai" not in imported_roots
    assert "fastapi" not in imported_roots
    assert "raw transcript" not in json.dumps(
        capability_json_schema(),
        sort_keys=True,
    ).lower()
