"""FastMCP wiring for the Jupyter notebook session."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import cast

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ResourceError, ToolError

from jupyter_mcp.models import (
    ExecuteCellResult,
    KernelRestartResult,
    MarkdownCellResult,
    NotebookContent,
)
from jupyter_mcp.session import JupyterOperationError, NotebookSession
from jupyter_mcp.settings import Settings


@asynccontextmanager
async def lifespan(_server: FastMCP) -> AsyncIterator[NotebookSession]:
    """Create shared state at startup and always release it at shutdown."""
    session = NotebookSession(Settings.from_env())
    try:
        yield session
    finally:
        await session.close()


mcp = FastMCP(
    "jupyter",
    instructions=(
        "Safely read and modify one configured live Jupyter notebook. "
        "Notebook mutations and kernel execution are serialized."
    ),
    lifespan=lifespan,
)


def _session(ctx: Context) -> NotebookSession:
    return cast(NotebookSession, ctx.request_context.lifespan_context)


@mcp.tool()
async def add_markdown_cell(cell_content: str, ctx: Context) -> MarkdownCellResult:
    """Append one markdown cell and return its verified index."""
    try:
        return await _session(ctx).add_markdown(cell_content)
    except JupyterOperationError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool()
async def add_execute_code_cell(cell_content: str, ctx: Context) -> ExecuteCellResult:
    """Append and execute one code cell, waiting for the final kernel reply.

    The cell and its side effects are never retried after execution begins.
    Rich MIME outputs such as HTML, images, and JSON are preserved.
    """
    try:
        return await _session(ctx).execute_code(cell_content)
    except JupyterOperationError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool()
async def read_notebook_content(ctx: Context) -> NotebookContent:
    """Read a consistent, structured snapshot of the configured notebook."""
    try:
        return await _session(ctx).read_notebook()
    except JupyterOperationError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool()
async def kernel_restart(ctx: Context) -> KernelRestartResult:
    """Close the existing session and start a fresh kernel."""
    try:
        return await _session(ctx).restart_kernel()
    except JupyterOperationError as exc:
        raise ToolError(str(exc)) from exc


@mcp.resource("jupyter://notebook", mime_type="application/json")
async def notebook_resource() -> str:
    """Expose notebook state as a read-only MCP resource."""
    try:
        content = await _session(mcp.get_context()).read_notebook()
    except JupyterOperationError as exc:
        raise ResourceError(str(exc)) from exc
    return content.model_dump_json()


@mcp.prompt()
def analyse_notebook() -> str:
    """Provide a reusable workflow for analyzing the configured notebook."""
    return (
        "Read jupyter://notebook, summarize the notebook's purpose and data flow, "
        "identify failed or suspicious cells, and suggest changes before mutating it."
    )


def main() -> None:
    """Run the local server over the standard stdio transport."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
