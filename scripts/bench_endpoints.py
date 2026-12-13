#!/usr/bin/env python3
"""Repeat identical GET requests and report server-side latency (Server-Timing `app;dur=`) per endpoint.

    python3 scripts/bench_endpoints.py http://127.0.0.1:8010 --token <JWT> --runs 30

Start the API with NEXOVA_SERVER_TIMING=1 (local only). Used for CACHING_REPORT.md. Standard library only.
"""
from __future__ import annotations

import argparse
import re
import statistics
import urllib.request

ENDPOINTS = [
    ("GET /api/incidents/summary", "/api/incidents/summary", False),
    ("GET /api/incidents", "/api/incidents", False),
    ("GET /api/incidents?status=open&branch=miami_office", "/api/incidents?status=open&branch=miami_office", False),
    ("GET /suppliers", "/suppliers", True),
    ("GET /suppliers?country=USA", "/suppliers?country=USA", True),
]


def timed(url: str, token: str | None) -> tuple[float, int]:
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"} if token else {})
    with urllib.request.urlopen(request) as response:
        body = response.read()
        match = re.search(r"app;dur=([0-9.]+)", response.headers.get("Server-Timing", ""))
        return float(match.group(1)), len(body)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base_url")
    parser.add_argument("--token", help="JWT of a manager/admin (needed for /suppliers)")
    parser.add_argument("--runs", type=int, default=30)
    args = parser.parse_args()
    print(f"{'endpoint':52} {'first ms':>9} {'median ms':>10} {'p95 ms':>8} {'KiB':>7}")
    for label, path, needs_auth in ENDPOINTS:
        if needs_auth and not args.token:
            continue
        samples = [timed(args.base_url + path, args.token if needs_auth else None) for _ in range(args.runs)]
        durations = [d for d, _ in samples]
        rest = sorted(durations[1:])
        p95 = rest[max(0, int(len(rest) * 0.95) - 1)]
        print(f"{label:52} {durations[0]:9.1f} {statistics.median(rest):10.1f} {p95:8.1f} {samples[0][1] / 1024:7.1f}")


if __name__ == "__main__":
    main()
