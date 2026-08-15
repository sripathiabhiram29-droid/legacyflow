"""Build the Stage 4 savings-balance capability from Stage 3 evidence."""

import argparse
import os
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from capability.models import (
    ApplicationMetadata,
    CapabilityMetadata,
    DataType,
    InputDefinition,
    OutputAvailableCheckpoint,
    OutputDefinition,
    RiskClass,
    TableCellTextExtraction,
)
from capability.parameterization import DiscoveredInput
from capability.recorder import CapabilityRecorder, discovery_result_from_transcript
from capability.schema import CapabilityArtifact
from capability.serialization import (
    capability_path,
    load_discovery_transcript,
    save_capability_artifact,
)
from surface.models import LocatorBundle, LocatorStrategy, TargetLocator


DEFAULT_CAPABILITY_ID = "legacycore.member.lookup_savings_balance"
DEFAULT_TRANSCRIPT = PROJECT_ROOT / "evidence" / "stage3-discovery.jsonl"
DEFAULT_SCREENSHOT = PROJECT_ROOT / "evidence" / "stage3-discovery-final.png"


def parse_input_bindings(values: list[str]) -> dict[str, str]:
    bindings: dict[str, str] = {}
    for value in values:
        name, separator, discovered_value = value.partition("=")
        if not separator or not name or not discovered_value:
            raise ValueError("inputs must use NAME=DISCOVERED_VALUE")
        if name in bindings:
            raise ValueError(f"duplicate input binding: {name}")
        bindings[name] = discovered_value
    return bindings


def build_capability(
    *,
    transcript_path: str | Path,
    capability_id: str,
    member_id: str,
    discovery_model: str = "gpt-5.6-terra",
    screenshot_path: str | Path | None = None,
) -> CapabilityArtifact:
    source_path = Path(transcript_path)
    transcript = load_discovery_transcript(source_path)
    screenshot = str(screenshot_path) if screenshot_path is not None else None
    result = discovery_result_from_transcript(
        transcript,
        transcript_path=str(source_path),
        goal="Look up a member and return their current savings balance.",
        discovery_model=discovery_model,
        screenshot_path=screenshot,
    )
    return CapabilityRecorder.record(
        discovery_result=result,
        transcript=transcript,
        metadata=CapabilityMetadata(
            id=capability_id,
            name="Lookup Savings Balance",
            description=(
                "Locate an institution member and return the current balance "
                "of their savings account."
            ),
            version="1.0.0",
            schema_version="1.0",
            status="draft",
        ),
        application=ApplicationMetadata(
            vendor="LegacyCore",
            product="Banking Platform",
            surface_type="web",
            tenant="riverbank",
            version_hint="7.4",
        ),
        inputs=(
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
        outputs={
            "savings_balance": OutputDefinition(
                type=DataType.CURRENCY,
                required=True,
                description="Current savings account balance",
            )
        },
        output_extractions=(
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
        success_checkpoint=OutputAvailableCheckpoint(
            output="savings_balance",
            require_target_visible=True,
        ),
        risk=RiskClass.READ_ONLY,
    )


def print_summary(artifact: CapabilityArtifact, saved_path: Path) -> None:
    print("Capability created")
    print(f"\nID:\n{artifact.id}")
    print(f"\nVersion:\n{artifact.version}")
    print("\nInputs:")
    for name, definition in artifact.inputs.items():
        print(f"{name}: {definition.type.value}")
    print("\nOutputs:")
    for name, definition in artifact.outputs.items():
        print(f"{name}: {definition.type.value}")
    print(f"\nSteps:\n{len(artifact.steps)}")
    print(f"\nRisk:\n{artifact.risk.value}")
    print(f"\nStatus:\n{artifact.status.value}")
    print(f"\nSaved:\n{saved_path}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transcript", default=str(DEFAULT_TRANSCRIPT))
    parser.add_argument("--capability-id", default=DEFAULT_CAPABILITY_ID)
    parser.add_argument(
        "--input",
        action="append",
        default=[],
        help="Declared input binding as NAME=DISCOVERED_VALUE",
    )
    parser.add_argument("--output", help="Artifact output path")
    parser.add_argument(
        "--discovery-model",
        default=os.getenv("LEGACYFLOW_MODEL", "gpt-5.6-terra"),
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    try:
        bindings = parse_input_bindings(args.input)
        if set(bindings) != {"member_id"}:
            raise ValueError("exactly one --input member_id=VALUE is required")
        transcript_path = Path(args.transcript)
        screenshot_path = (
            DEFAULT_SCREENSHOT.relative_to(PROJECT_ROOT)
            if DEFAULT_SCREENSHOT.exists()
            else None
        )
        artifact = build_capability(
            transcript_path=transcript_path,
            capability_id=args.capability_id,
            member_id=bindings["member_id"],
            discovery_model=args.discovery_model,
            screenshot_path=screenshot_path,
        )
        destination = (
            Path(args.output)
            if args.output
            else capability_path(
                PROJECT_ROOT / "capabilities",
                capability_id=artifact.id,
                version=artifact.version,
            )
        )
        saved_path = save_capability_artifact(artifact, destination)
    except (OSError, ValueError) as exc:
        print(f"Capability build failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    print_summary(artifact, saved_path)


if __name__ == "__main__":
    main()
