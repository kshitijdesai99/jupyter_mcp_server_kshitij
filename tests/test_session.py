from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

import pytest

from jupyter_mcp.session import JupyterOperationError, NotebookSession
from jupyter_mcp.settings import Settings


class FakeKernel:
    def __init__(self) -> None:
        self.has_kernel = False
        self.id = "kernel-1"
        self.interrupt_count = 0
        self.stop_count = 0

    def start(self, **_kwargs: Any) -> None:
        self.has_kernel = True

    def stop(self) -> None:
        self.stop_count += 1
        self.has_kernel = False

    def interrupt(self, **_kwargs: Any) -> None:
        self.interrupt_count += 1


class FakeNotebook:
    def __init__(
        self,
        execute: Callable[[int], dict[str, Any]] | None = None,
    ) -> None:
        self.synced = False
        self.cells: list[dict[str, Any]] = []
        self.execute = execute or (
            lambda _index: {"status": "ok", "execution_count": 1, "outputs": []}
        )
        self.add_code_count = 0
        self.stop_count = 0

    async def start(self) -> None:
        self.synced = True

    async def wait_until_synced(self) -> None:
        self.synced = True

    async def stop(self) -> None:
        self.stop_count += 1
        self.synced = False

    def add_code_cell(self, source: str) -> int:
        self.add_code_count += 1
        self.cells.append(
            {
                "cell_type": "code",
                "source": source,
                "execution_count": None,
                "outputs": [],
            }
        )
        return len(self.cells) - 1

    def add_markdown_cell(self, source: str) -> int:
        self.cells.append({"cell_type": "markdown", "source": source})
        return len(self.cells) - 1

    def execute_cell(self, index: int, _kernel: FakeKernel, **_kwargs: Any) -> dict[str, Any]:
        reply = self.execute(index)
        self.cells[index]["execution_count"] = reply.get("execution_count")
        self.cells[index]["outputs"] = reply.get("outputs", [])
        return reply

    def as_dict(self) -> dict[str, Any]:
        return {"cells": self.cells}

    def __getitem__(self, index: int) -> dict[str, Any]:
        return self.cells[index]


def make_session(
    notebook: FakeNotebook,
    kernel: FakeKernel | None = None,
    *,
    execution_timeout: float = 0.1,
) -> tuple[NotebookSession, FakeKernel]:
    kernel = kernel or FakeKernel()
    settings = Settings(
        server_url="http://example.test",
        token="token",
        execution_timeout=execution_timeout,
        connection_timeout=0.1,
        connection_attempts=1,
    )
    session = NotebookSession(
        settings,
        kernel_factory=lambda **_kwargs: kernel,
        notebook_factory=lambda *_args, **_kwargs: notebook,
        websocket_url_factory=lambda **_kwargs: "ws://example.test/notebook",
    )
    return session, kernel


@pytest.mark.asyncio
async def test_waits_for_final_reply_even_after_early_output() -> None:
    def execute(_index: int) -> dict[str, Any]:
        time.sleep(0.05)
        return {
            "status": "ok",
            "execution_count": 1,
            "outputs": [
                {"output_type": "stream", "name": "stdout", "text": "started\n"},
                {"output_type": "stream", "name": "stdout", "text": "finished\n"},
            ],
        }

    session, _ = make_session(FakeNotebook(execute))
    started = time.perf_counter()

    result = await session.execute_code("print('started')")

    assert time.perf_counter() - started >= 0.04
    assert [output.text for output in result.outputs] == ["started\n", "finished\n"]


@pytest.mark.asyncio
async def test_no_output_execution_finishes_from_reply() -> None:
    session, _ = make_session(FakeNotebook())

    result = await session.execute_code("x = 10")

    assert result.status == "ok"
    assert result.outputs == []


@pytest.mark.asyncio
async def test_execution_exception_does_not_retry_cell_or_side_effect() -> None:
    def disconnect(_index: int) -> dict[str, Any]:
        raise ConnectionError("socket closed")

    notebook = FakeNotebook(disconnect)
    session, _ = make_session(notebook)

    with pytest.raises(JupyterOperationError, match="outcome is unknown"):
        await session.execute_code("send_email()")

    assert notebook.add_code_count == 1
    assert len(notebook.cells) == 1


@pytest.mark.asyncio
async def test_timeout_interrupts_kernel() -> None:
    def timeout(_index: int) -> dict[str, Any]:
        raise TimeoutError

    session, kernel = make_session(FakeNotebook(timeout), execution_timeout=2.0)

    with pytest.raises(JupyterOperationError, match="timed out after 2 seconds"):
        await session.execute_code("while True: pass")

    assert kernel.interrupt_count == 1


@pytest.mark.asyncio
async def test_kernel_error_is_a_failure() -> None:
    notebook = FakeNotebook(
        lambda _index: {
            "status": "error",
            "execution_count": 1,
            "outputs": [
                {
                    "output_type": "error",
                    "ename": "ValueError",
                    "evalue": "bad value",
                    "traceback": ["ValueError: bad value"],
                }
            ],
        }
    )
    session, _ = make_session(notebook)

    with pytest.raises(JupyterOperationError, match="ValueError: bad value"):
        await session.execute_code("raise ValueError('bad value')")


@pytest.mark.asyncio
async def test_operations_on_one_notebook_are_serialized() -> None:
    active = 0
    max_active = 0

    def execute(_index: int) -> dict[str, Any]:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        time.sleep(0.03)
        active -= 1
        return {"status": "ok", "execution_count": 1, "outputs": []}

    session, _ = make_session(FakeNotebook(execute))

    await asyncio.gather(session.execute_code("a = 1"), session.execute_code("b = 2"))

    assert max_active == 1


@pytest.mark.asyncio
async def test_read_uses_public_snapshot_and_preserves_rich_output() -> None:
    notebook = FakeNotebook()
    notebook.cells = [
        {"cell_type": "markdown", "source": "# Heading"},
        {
            "cell_type": "code",
            "source": "display(data)",
            "execution_count": 3,
            "outputs": [
                {
                    "output_type": "display_data",
                    "data": {"text/html": "<table></table>", "image/png": "base64"},
                    "metadata": {},
                }
            ],
        },
    ]
    session, _ = make_session(notebook)

    content = await session.read_notebook()

    assert content.total_cells == 2
    assert content.cells[1].outputs[0].data["image/png"] == "base64"


@pytest.mark.asyncio
async def test_restart_closes_old_clients_and_creates_fresh_ones() -> None:
    notebooks = [FakeNotebook(), FakeNotebook()]
    kernels = [FakeKernel(), FakeKernel()]
    first_notebook = notebooks[0]
    first_kernel = kernels[0]
    settings = Settings(connection_attempts=1, connection_timeout=0.1)
    session = NotebookSession(
        settings,
        kernel_factory=lambda **_kwargs: kernels.pop(0),
        notebook_factory=lambda *_args, **_kwargs: notebooks.pop(0),
        websocket_url_factory=lambda **_kwargs: "ws://example.test/notebook",
    )

    await session.read_notebook()
    result = await session.restart_kernel()

    assert first_notebook.stop_count == 1
    assert first_kernel.stop_count == 1
    assert result.kernel_id == "kernel-1"
