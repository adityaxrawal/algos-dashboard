"""A stand-in for `algod` (M33.3 tests and the e2e stack): prints what it was asked, a progress line and a JSON summary,
optionally sleeps, then exits with a chosen code. Point the dashboard at it with
`ALGOD_COMMAND="<python> -m algo_dashboard.testing.fake_algod"`.

Behaviour comes from the environment so a test can set it per run: `FAKE_ALGOD_EXIT` (code, default 0),
`FAKE_ALGOD_SLEEP` (seconds, default 0) and `FAKE_ALGOD_SLOW` (commands that sleep 600 s unless FAKE_ALGOD_SLEEP is set;
default `bars-backfill,fno-backfill`); `FAKE_ALGOD_LEAK=1` prints a token-shaped string (the tail must redact it)."""

from __future__ import annotations

import json
import os
import sys
import time


def main() -> int:
    argv = sys.argv[1:]
    cmd = argv[0] if argv else ""
    print(f"fake algod: {' '.join(argv)}", flush=True)
    if os.environ.get("FAKE_ALGOD_LEAK") == "1":
        print("access_token=eyJhbGciOiJIUzI1NiJ9.eyJleHAiOjE3MDAwMDAwMDB9.c2lnbmF0dXJlc2ln", flush=True)
    slow = set(filter(None, os.environ.get("FAKE_ALGOD_SLOW", "bars-backfill,fno-backfill").split(",")))
    sleep = float(os.environ.get("FAKE_ALGOD_SLEEP") or (600 if cmd in slow else 0))
    end = time.monotonic() + sleep
    i = 0
    while time.monotonic() < end:
        i += 1
        print(f"working {i}", flush=True)
        time.sleep(min(0.2, max(0.0, end - time.monotonic())))
    print(json.dumps({"requests": 3, "written": 2, "failed": 0}), flush=True)
    return int(os.environ.get("FAKE_ALGOD_EXIT", "0"))


if __name__ == "__main__":
    sys.exit(main())
