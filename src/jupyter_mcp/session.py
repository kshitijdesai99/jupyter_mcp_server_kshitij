"""Lifecycle and concurrency management for one Jupyter notebook session."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from pathlib import PurePosixPath
from time import perf_counter
from typing import Any

from jupyter_kernel_client import KernelClient
from jupyter_nbmodel_client import (
    NbModelClient,
    get_jupyter_notebook_websocket_url,
)

from jupyter_mcp.models import (
    Cell,
    ExecuteCellResult,
    KernelRestartResult,
    MarkdownCellResult,
    NotebookContent,
)
from jupyter_mcp.output_parser import parse_outputs
from jupyter_mcp.settings import Settings

logger = logging.getLogger(__name__)

KernelFactory = Callable[..., KernelClient]
NotebookFactory = Callable[..., NbModelClient]
WebsocketURLFactory = Callable[..., str]


class JupyterOperationError(RuntimeError):
    """A safe, user-facing failure from a notebook operation."""


class NotebookSession:
    """Own one kernel/notebook pair and serialize every operation on it.

    Connections are opened lazily so importing the MCP server never requires a
    running Jupyter instance. Connection attempts may be retried, but once a cell
    is appended no operation is automatically repeated.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        kernel_factory: KernelFactory = KernelClient,
        notebook_factory: NotebookFactory = NbModelClient,
        websocket_url_factory: WebsocketURLFactory = get_jupyter_notebook_websocket_url,
    ) -> None:
        self.settings = settings
        self._kernel_factory = kernel_factory
        self._notebook_factory = notebook_factory
        self._websocket_url_factory = websocket_url_factory
        self._kernel: KernelClient | None = None
        self._notebook: NbModelClient | None = None
        self._lock = asyncio.Lock()
        self._broken = False

    async def add_markdown(self, source: str) -> MarkdownCellResult:
        """Append and verify exactly one markdown cell."""
        async with self._lock:
            _, notebook = await self._ensure_connected()
            try:
                cell_index = notebook.add_markdown_cell(source)
                created_cell = notebook[cell_index]
            except Exception as exc:
                self._broken = True
                raise JupyterOperationError(
                    "Markdown mutation may have completed, but its outcome could not be confirmed"
                ) from exc

            if created_cell.get("cell_type") != "markdown":
                self._broken = True
                raise JupyterOperationError("Jupyter created a cell with the wrong type")

            return MarkdownCellResult(
                notebook_path=self.settings.notebook_path,
                cell_index=cell_index,
            )

    async def execute_code(self, source: str) -> ExecuteCellResult:
        """Append one code cell and wait for the kernel's final execution reply."""
        async with self._lock:
            kernel, notebook = await self._ensure_connected()
            try:
                cell_index = notebook.add_code_cell(source)
            except Exception as exc:
                self._broken = True
                raise JupyterOperationError(
                    "Code-cell mutation may have completed, but its outcome could not be confirmed"
                ) from exc

            started = perf_counter()
            execution = asyncio.create_task(
                asyncio.to_thread(
                    notebook.execute_cell,
                    cell_index,
                    kernel,
                    timeout=self.settings.execution_timeout,
                )
            )
            try:
                reply = await asyncio.shield(execution)
            except asyncio.CancelledError:
                # A worker thread cannot be cancelled. Interrupt it and keep the
                # session lock until the execution call actually returns.
                await self._finish_cancelled_execution(kernel, execution)
                self._broken = True
                raise
            except TimeoutError as exc:
                await self._interrupt(kernel)
                raise JupyterOperationError(
                    f"Kernel execution timed out after {self.settings.execution_timeout:g} seconds"
                ) from exc
            except Exception as exc:
                self._broken = True
                raise JupyterOperationError(
                    "Execution started, but the final outcome is unknown; the cell was not retried"
                ) from exc

            outputs = parse_outputs(reply.get("outputs") or [])
            if reply.get("status") != "ok":
                error = next(
                    (output for output in reversed(outputs) if output.output_type == "error"),
                    None,
                )
                detail = f": {error.ename}: {error.evalue}" if error else ""
                raise JupyterOperationError(f"Kernel execution failed{detail}")

            return ExecuteCellResult(
                notebook_path=self.settings.notebook_path,
                cell_index=cell_index,
                execution_count=reply.get("execution_count"),
                outputs=outputs,
                duration_ms=round((perf_counter() - started) * 1000),
            )

    async def read_notebook(self) -> NotebookContent:
        """Return a consistent notebook snapshot through the client's public API."""
        async with self._lock:
            _, notebook = await self._ensure_connected()
            try:
                raw_cells = notebook.as_dict().get("cells", [])
                cells = [self._parse_cell(index, cell) for index, cell in enumerate(raw_cells)]
            except Exception as exc:
                self._broken = True
                raise JupyterOperationError(
                    "Could not read a consistent notebook snapshot"
                ) from exc

            return NotebookContent(
                notebook_path=self.settings.notebook_path,
                cells=cells,
                total_cells=len(cells),
            )

    async def restart_kernel(self) -> KernelRestartResult:
        """Discard the current session and create a clean kernel/notebook pair."""
        async with self._lock:
            await self._close_unlocked()
            kernel, _ = await self._ensure_connected()
            return KernelRestartResult(kernel_id=kernel.id)

    async def close(self) -> None:
        """Close all owned resources; safe to call more than once."""
        async with self._lock:
            await self._close_unlocked()

    async def _ensure_connected(self) -> tuple[KernelClient, NbModelClient]:
        if self._connection_is_healthy():
            return self._require_clients()

        await self._close_unlocked()
        last_error: Exception | None = None
        for attempt in range(1, self.settings.connection_attempts + 1):
            try:
                await self._connect_once()
                return self._require_clients()
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "Jupyter connection attempt %d/%d failed",
                    attempt,
                    self.settings.connection_attempts,
                )
                await self._close_unlocked()

        raise JupyterOperationError(
            f"Could not connect to Jupyter at {self.settings.server_url}"
        ) from last_error

    async def _connect_once(self) -> None:
        kernel = self._kernel_factory(
            server_url=self.settings.server_url,
            token=self.settings.token,
        )
        self._kernel = kernel
        await asyncio.to_thread(
            kernel.start,
            path=self._kernel_path(),
            timeout=self.settings.connection_timeout,
        )

        websocket_url = self._websocket_url_factory(
            server_url=self.settings.server_url,
            token=self.settings.token,
            path=self.settings.notebook_path,
        )
        notebook = self._notebook_factory(websocket_url, path=self.settings.notebook_path)
        self._notebook = notebook
        await asyncio.wait_for(notebook.start(), timeout=self.settings.connection_timeout)
        if not notebook.synced:
            await asyncio.wait_for(
                notebook.wait_until_synced(),
                timeout=self.settings.connection_timeout,
            )
        self._broken = False

    def _connection_is_healthy(self) -> bool:
        if self._broken or self._kernel is None or self._notebook is None:
            return False
        try:
            return self._kernel.has_kernel and self._notebook.synced
        except Exception:
            return False

    def _require_clients(self) -> tuple[KernelClient, NbModelClient]:
        if self._kernel is None or self._notebook is None:  # pragma: no cover - invariant guard
            raise RuntimeError("Session clients are not initialized")
        return self._kernel, self._notebook

    async def _interrupt(self, kernel: KernelClient) -> None:
        try:
            await asyncio.to_thread(kernel.interrupt, timeout=self.settings.connection_timeout)
        except Exception:
            self._broken = True
            logger.exception("Failed to interrupt the timed-out kernel")

    async def _finish_cancelled_execution(
        self,
        kernel: KernelClient,
        execution: asyncio.Task[dict[str, Any]],
    ) -> None:
        await self._interrupt(kernel)
        try:
            await execution
        except Exception:
            pass

    async def _close_unlocked(self) -> None:
        notebook, self._notebook = self._notebook, None
        kernel, self._kernel = self._kernel, None
        self._broken = False

        if notebook is not None:
            try:
                await notebook.stop()
            except Exception:
                logger.exception("Failed to stop the notebook client")
        if kernel is not None:
            try:
                await asyncio.to_thread(kernel.stop)
            except Exception:
                logger.exception("Failed to stop the kernel client")

    def _kernel_path(self) -> str | None:
        parent = str(PurePosixPath(self.settings.notebook_path).parent)
        return None if parent == "." else parent

    @staticmethod
    def _parse_cell(index: int, cell: Mapping[str, Any]) -> Cell:
        cell_type = str(cell.get("cell_type", "unknown"))
        outputs = parse_outputs(cell.get("outputs") or []) if cell_type == "code" else []
        return Cell(
            index=index,
            cell_type=cell_type,
            source=str(cell.get("source", "")),
            execution_count=cell.get("execution_count"),
            outputs=outputs,
        )
