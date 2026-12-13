"""Telemetry settings read from the environment (the pattern the storage phase builds on)."""

import os

DEFAULT_TELEMETRY_ENDPOINT = "http://localhost:8000/telemetry/events"


def telemetry_endpoint() -> str:
    """URL where telemetry batches are delivered (TELEMETRY_ENDPOINT). Not used to forward traffic yet."""
    return os.environ.get("TELEMETRY_ENDPOINT", "").strip() or DEFAULT_TELEMETRY_ENDPOINT
