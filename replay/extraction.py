"""Deterministic implementations of capability output extraction contracts."""

from dataclasses import dataclass
import re

from capability.models import ReadTextExtraction, TableCellTextExtraction
from replay.errors import ReplayExtractionError
from surface.base import Surface
from surface.models import LocatorResolutionEvidence


@dataclass(frozen=True)
class ExtractedOutput:
    output: str
    value: str
    resolution: LocatorResolutionEvidence
    current_url: str


def _table_rows(text: str) -> tuple[tuple[str, ...], ...]:
    rows: list[tuple[str, ...]] = []
    for line in text.splitlines():
        normalized = line.strip()
        if not normalized:
            continue
        cells = tuple(cell.strip() for cell in re.split(r"\t+", normalized))
        rows.append(cells)
    return tuple(rows)


def extract_table_cell(
    text: str,
    extraction: TableCellTextExtraction,
) -> str:
    """Select one exact row and column from tabular Surface text."""

    rows = _table_rows(text)
    if len(rows) < 2:
        raise ReplayExtractionError(extraction, "table has no data rows")

    headers = rows[0]
    if headers.count(extraction.row_column) != 1:
        raise ReplayExtractionError(
            extraction,
            f"row column {extraction.row_column!r} was not found exactly once",
        )
    if headers.count(extraction.value_column) != 1:
        raise ReplayExtractionError(
            extraction,
            f"value column {extraction.value_column!r} was not found exactly once",
        )

    row_index = headers.index(extraction.row_column)
    value_index = headers.index(extraction.value_column)
    required_width = max(row_index, value_index) + 1
    matches = [
        row
        for row in rows[1:]
        if len(row) >= required_width and row[row_index] == extraction.row_value
    ]
    if len(matches) != 1:
        raise ReplayExtractionError(
            extraction,
            f"expected exactly one row where {extraction.row_column!r} equals "
            f"{extraction.row_value!r}; found {len(matches)}",
        )

    value = matches[0][value_index].strip()
    if not value:
        raise ReplayExtractionError(extraction, "matched table cell is empty")
    return value


async def extract_output(
    surface: Surface,
    extraction: ReadTextExtraction | TableCellTextExtraction,
) -> ExtractedOutput:
    """Execute one typed output extraction through the generic Surface."""

    read_result = await surface.read(extraction.target)
    if isinstance(extraction, ReadTextExtraction):
        value = read_result.text.strip()
        if not value:
            raise ReplayExtractionError(extraction, "target text is empty")
    else:
        value = extract_table_cell(read_result.text, extraction)
    return ExtractedOutput(
        output=extraction.output,
        value=value,
        resolution=read_result.resolution,
        current_url=read_result.url,
    )
