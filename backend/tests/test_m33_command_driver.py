"""M33.3 command driver: keeps the Mac awake while a dashboard run goes (as `make data-*` does with `caffeinate -is`),
and a step that cannot start is a failed step (exit 127), not a crashed run."""

from __future__ import annotations

import json
import os
import shlex
import stat
import sys
import time
from pathlib import Path

from algo_dashboard.ops import command_driver as drv

FAKE = [sys.executable, "-m", "algo_dashboard.testing.fake_algod"]


def _plan(tmp_path: Path, steps: list[list[str]], prefix_len: int = len(FAKE)) -> dict:
    return {"steps": steps, "prefix_len": prefix_len, "log": str(tmp_path / "run.log"),
            "exit_file": str(tmp_path / "run.exit.json"), "report": None}


def _fake_caffeinate(tmp_path: Path) -> tuple[Path, Path]:
    """A stand-in that records its argv and its pid, then waits to be stopped."""
    seen = tmp_path / "caffeinate.json"
    body = tmp_path / "caffeinate.py"
    body.write_text("import json, os, sys, time\n"
                    f"open({str(seen)!r}, 'w').write(json.dumps({{'argv': sys.argv[1:], 'pid': os.getpid()}}))\n"
                    "time.sleep(60)\n")
    script = tmp_path / "caffeinate"  # sh + exec: the venv path may hold spaces, which a shebang cannot
    script.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(body))} \"$@\"\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script, seen


def _gone(pid: int, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        try:  # reap it if it is our child
            os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            pass
        time.sleep(0.05)
    return False


def test_the_run_keeps_the_mac_awake_and_lets_go_at_the_end(tmp_path, monkeypatch, capfd):
    script, seen = _fake_caffeinate(tmp_path)
    monkeypatch.setattr(drv, "CAFFEINATE", str(script))
    monkeypatch.setenv("FAKE_ALGOD_SLEEP", "1")
    assert drv.run(_plan(tmp_path, [[*FAKE, "data-status"]])) == 0
    info = json.loads(seen.read_text())
    assert info["argv"] == ["-is", "-w", str(os.getpid())]  # also ends by itself when the driver goes
    assert _gone(info["pid"])


def test_no_caffeinate_is_fine(tmp_path, monkeypatch, capfd):
    monkeypatch.setattr(drv, "CAFFEINATE", str(tmp_path / "missing"))
    assert drv.run(_plan(tmp_path, [[*FAKE, "data-status"]])) == 0



def test_a_step_that_cannot_start_fails_with_127_and_the_rest_still_run(tmp_path, monkeypatch, capfd):
    monkeypatch.setattr(drv, "CAFFEINATE", str(tmp_path / "missing"))
    missing = str(tmp_path / "no-such-algod")
    rc = drv.run(_plan(tmp_path, [[missing, "data-status"], [*FAKE, "data-status"]], prefix_len=1))
    assert rc == 127
    out = json.loads((tmp_path / "run.exit.json").read_text())
    assert out["exit_code"] == 127
    assert [s["exit_code"] for s in out["steps"]] == [127, 0]
    assert out["steps"][0]["pid"] is None
    assert "could not start" in capfd.readouterr().out
