"""Convert nbformat output dictionaries into stable result models."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from jupyter_mcp.models import (
    CellOutput,
    DisplayOutput,
    ErrorOutput,
    ExecuteResultOutput,
    StreamOutput,
    UnknownOutput,
)


def _text(value: Any) -> str:
    """Normalize Jupyter's string-or-lines fields to one string."""
    if isinstance(value, str):
        return value
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        return "".join(str(part) for part in value)
    return "" if value is None else str(value)


def parse_output(output: Mapping[str, Any]) -> CellOutput:
    """Parse one nbformat output while retaining rich MIME bundles."""
    output_type = str(output.get("output_type", "unknown"))

    if output_type == "stream":
        return StreamOutput(
            output_type="stream",
            name=str(output.get("name", "stdout")),
            text=_text(output.get("text", "")),
        )
    if output_type == "display_data":
        return DisplayOutput(
            output_type="display_data",
            data=dict(output.get("data") or {}),
            metadata=dict(output.get("metadata") or {}),
        )
    if output_type == "execute_result":
        return ExecuteResultOutput(
            output_type="execute_result",
            data=dict(output.get("data") or {}),
            metadata=dict(output.get("metadata") or {}),
            execution_count=output.get("execution_count"),
        )
    if output_type == "error":
        traceback = output.get("traceback") or []
        traceback_text = traceback if isinstance(traceback, str) else "\n".join(map(str, traceback))
        return ErrorOutput(
            output_type="error",
            ename=str(output.get("ename", "Error")),
            evalue=str(output.get("evalue", "")),
            traceback=traceback_text,
        )

    return UnknownOutput(
        output_type="unknown",
        original_type=output_type,
        data=dict(output),
    )


def parse_outputs(outputs: Sequence[Mapping[str, Any]]) -> list[CellOutput]:
    """Parse an ordered sequence of notebook outputs."""
    return [parse_output(output) for output in outputs]
