#!/usr/bin/env python3
"""Collect the rolling 5-day minute-bar window. Run this daily (cron/launchd)
to build your own intraday history — Dhan only serves the last 5 trading days."""

import sys

from algo_dashboard.cli import main

if __name__ == "__main__":
    sys.exit(main(["collect-bars", *sys.argv[1:]]))
