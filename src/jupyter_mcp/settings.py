"""Environment-backed server settings."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _positive_float(name: str, default: float) -> float:
    raw_value = os.getenv(name)
    value = default if raw_value is None else float(raw_value)
    if value <= 0:
        raise ValueError(f"{name} must be greater than zero")
    return value


@dataclass(frozen=True, slots=True)
class Settings:
    """Connection settings for the single managed notebook session."""

    notebook_path: str = "notebook.ipynb"
    server_url: str = "http://localhost:8888"
    token: str = ""
    connection_timeout: float = 15.0
    execution_timeout: float = 30.0
    connection_attempts: int = 2

    @classmethod
    def from_env(cls) -> Settings:
        """Load settings without performing any network operations."""
        attempts = int(os.getenv("CONNECTION_ATTEMPTS", "2"))
        if attempts < 1:
            raise ValueError("CONNECTION_ATTEMPTS must be at least one")

        notebook_path = os.getenv("NOTEBOOK_PATH", "notebook.ipynb").strip()
        if not notebook_path:
            raise ValueError("NOTEBOOK_PATH cannot be empty")

        return cls(
            notebook_path=notebook_path,
            server_url=os.getenv("SERVER_URL", "http://localhost:8888").rstrip("/"),
            token=os.getenv("TOKEN", ""),
            connection_timeout=_positive_float("CONNECTION_TIMEOUT_SECONDS", 15.0),
            execution_timeout=_positive_float("EXECUTION_TIMEOUT_SECONDS", 30.0),
            connection_attempts=attempts,
        )
