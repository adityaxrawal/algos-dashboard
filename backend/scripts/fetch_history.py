#!/usr/bin/env python3
"""Fetch daily history for a symbol into the parquet store. Wrapper around `algod fetch-history`."""

import sys

from algo_dashboard.cli import main

if __name__ == "__main__":
    sys.exit(main(["fetch-history", *sys.argv[1:]]))
