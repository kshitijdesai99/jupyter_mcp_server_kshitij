"""Structured MCP result models."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field


class StreamOutput(BaseModel):
    """Text written to stdout or stderr."""

    output_type: Literal["stream"]
    name: str
    text: str


class DisplayOutput(BaseModel):
    """Rich display data, including HTML, images, JSON, and plain text."""

    output_type: Literal["display_data"]
    data: dict[str, Any]
    metadata: dict[str, Any] = Field(default_factory=dict)


class ExecuteResultOutput(BaseModel):
    """The rich value of the final expression in a code cell."""

    output_type: Literal["execute_result"]
    data: dict[str, Any]
    metadata: dict[str, Any] = Field(default_factory=dict)
    execution_count: int | None = None


class ErrorOutput(BaseModel):
    """A normalized kernel exception."""

    output_type: Literal["error"]
    ename: str
    evalue: str
    traceback: str


class UnknownOutput(BaseModel):
    """A forward-compatible representation of an unrecognized output type."""

    output_type: Literal["unknown"]
    original_type: str
    data: dict[str, Any]


CellOutput = Annotated[
    StreamOutput | DisplayOutput | ExecuteResultOutput | ErrorOutput | UnknownOutput,
    Field(discriminator="output_type"),
]


class Cell(BaseModel):
    """A notebook cell returned by the read tool and resource."""

    index: int
    cell_type: str
    source: str
    execution_count: int | None = None
    outputs: list[CellOutput] = Field(default_factory=list)


class NotebookContent(BaseModel):
    """A structured snapshot of the configured notebook."""

    notebook_path: str
    cells: list[Cell]
    total_cells: int


class MarkdownCellResult(BaseModel):
    """Details of a newly appended markdown cell."""

    notebook_path: str
    cell_index: int


class ExecuteCellResult(BaseModel):
    """Successful code-cell execution details."""

    notebook_path: str
    cell_index: int
    status: Literal["ok"] = "ok"
    execution_count: int | None
    outputs: list[CellOutput]
    duration_ms: int


class KernelRestartResult(BaseModel):
    """Identity of the fresh kernel created by a restart."""

    kernel_id: str | None
