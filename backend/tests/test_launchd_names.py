"""macOS Login Items show the file name of a launch agent's program, so every job showed as `caffeinate`, `algod` or
`python`. Each agent now runs a launcher script named after its job (owner, 2026-12-11: short `algod-…` names, labels
unchanged); the launcher `exec`s exactly the command the agent ran before."""

from __future__ import annotations

import os
import plistlib
import shlex
from pathlib import Path

from algo_dashboard.ops.launchd import (
    LAUNCHERS,
    build_launchd_plists,
    install_launchd_plists,
    launcher_commands,
)

EXPECTED = {
    "com.algod.api.plist": "algod-server",
    "com.algod.caffeinate.plist": "algod-keep-awake",
    "com.algod.nightly.plist": "algod-nightly",
    "com.algod.morning-check.plist": "algod-morning-check",
    "com.algod.scheduler.plist": "algod-eod-report",
}


def test_each_agent_runs_a_launcher_named_after_its_job(tmp_path):
    plists = build_launchd_plists(repo_dir=tmp_path, logs_dir=tmp_path / "logs", bin_dir=tmp_path / "bin")
    assert set(plists) == set(EXPECTED)
    for name, launcher in EXPECTED.items():
        p = plistlib.loads(plists[name])
        assert p["ProgramArguments"] == [str(tmp_path / "bin" / launcher)], name
        assert p["Label"] == name.removesuffix(".plist")  # labels unchanged (runbook, data health)
    assert set(LAUNCHERS.values()) == set(EXPECTED.values())


def test_launchers_keep_the_commands_the_agents_ran(tmp_path):
    py = tmp_path / "v" / "bin" / "python"
    algod = str(py.parent / "algod")
    cmds = launcher_commands(repo_dir=tmp_path, python_bin=py)
    assert cmds["algod-server"] == [str(py), "-m", "uvicorn", "algo_dashboard.api:app", "--host", "127.0.0.1",
                                    "--port", "8000"]
    assert cmds["algod-keep-awake"] == ["/usr/bin/caffeinate", "-dimsu", "-t", "25200"]
    assert cmds["algod-nightly"] == ["/usr/bin/caffeinate", "-is", algod, "nightly"]
    assert cmds["algod-morning-check"] == ["/usr/bin/caffeinate", "-is", algod, "data-health", "--alert"]
    assert cmds["algod-eod-report"] == [algod, "eod-report", "--flush-alerts"]


def test_install_writes_executable_launchers_that_exec_the_command(tmp_path):
    repo = tmp_path / "my repo"  # a space, like the real path
    written = install_launchd_plists(repo_dir=repo, target_dir=tmp_path / "agents", logs_dir=tmp_path / "logs",
                                     bin_dir=tmp_path / "App Support" / "bin")
    assert len(written) == 5
    nightly = tmp_path / "App Support" / "bin" / "algod-nightly"
    assert os.access(nightly, os.X_OK)
    text = nightly.read_text()
    assert text.startswith("#!/bin/sh\n")
    exec_line = next(line for line in text.splitlines() if line.startswith("exec "))
    assert shlex.split(exec_line)[1:] == launcher_commands(repo_dir=repo)["algod-nightly"]
    agent = plistlib.loads((tmp_path / "agents" / "com.algod.nightly.plist").read_bytes())
    assert Path(agent["ProgramArguments"][0]) == nightly
