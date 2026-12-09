"""Process-per-deployment isolation.

The CHILD process runs the strategy loop (a normal `PaperWorker`); the PARENT keeps everything that must stay singular:

* the real broker (paper state or the Dhan client, its credentials and the shared rate limiter),
* the real quote feed,
* the database writer for control-plane state (the child writes its own journal rows to the same SQLite file; WAL).

Every broker/feed call the loop makes is an RPC to the parent, so a strategy that crashes, leaks memory or deadlocks can only
take down its own child — never the API or another deployment — and rate limits are still enforced in one place. Control
(pause/resume/stop/kill/flatten/snapshot/logs) goes the other way over a second pipe.

The child is a clean `python -m algo_dashboard.execution.isolated` subprocess that connects back over authenticated local
sockets — NOT `multiprocessing` spawn, which re-imports the parent's `__main__` script in every child (and would re-run an
unguarded entry-point script, including its server start-up). The spec arrives on stdin, so nothing sensitive is in argv;
broker credentials never leave the parent.

Default since 2026-12-02; set `DEPLOYMENT_ISOLATION=thread` to run loops in-process. Verified against the fake Dhan only.
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import pickle  # nosec B403 - only the self-round-trip in _portable and PicklingError; the wire is HMAC-authkeyed localhost
import secrets
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from multiprocessing.connection import Client, Listener
from pathlib import Path
from typing import Any

from ..db import Database
from ..errors import AppError
from ..strategies import registry as strategy_registry
from ..types import Instrument
from .broker import Broker, OrderResult
from .paper_worker import PaperWorker

logger = logging.getLogger(__name__)
DEFAULT_TIMEOUT = 30.0
START_TIMEOUT = 90.0  # a spawned child re-imports pandas etc.


class RemoteCallError(RuntimeError):
    """The remote end refused or failed a call in a way that cannot be re-raised as its original type."""


# ---- RPC ---------------------------------------------------------------------------------------------------------------


class RpcServer:
    """Serves `target.method(*args, **kwargs)` calls arriving on one Pipe end. Public callables only."""

    def __init__(self, conn: Any, targets: dict[str, object], name: str = "rpc") -> None:
        self.conn, self.targets = conn, targets
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True, name=f"{name}-server")

    def start(self) -> None:
        self._thread.start()

    def is_serving(self) -> bool:
        return self._thread.is_alive() and not self._stop.is_set()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=3)
        try:
            self.conn.close()
        except OSError:
            pass

    def _call(self, target: str, method: str, args: tuple, kwargs: dict) -> Any:
        obj = self.targets.get(target)
        if obj is None or method.startswith("_"):
            raise RemoteCallError(f"unknown remote target {target}.{method}")
        fn = getattr(obj, method, None)
        if not callable(fn):
            raise RemoteCallError(f"{target}.{method} is not a callable")
        return fn(*args, **kwargs)

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                if not self.conn.poll(0.2):
                    continue
                req_id, target, method, args, kwargs = self.conn.recv()
            except (EOFError, OSError):
                return
            try:
                reply: tuple = (req_id, "ok", self._call(target, method, args, kwargs))
            except Exception as exc:  # noqa: BLE001 - everything is reported to the caller
                reply = (req_id, "err", _portable(exc))
            try:
                self.conn.send(reply)
            except (OSError, pickle.PicklingError, TypeError):
                try:
                    self.conn.send((req_id, "err", RemoteCallError("result could not be sent back")))
                except OSError:
                    return


def _portable(exc: Exception) -> Exception:
    """The exception itself when it survives a pickle round trip (so `except AuthError` still works), else a text copy."""
    try:
        pickle.loads(pickle.dumps(exc))  # nosec B301 - round-trips our own in-memory object; no external bytes
        return exc
    except Exception:  # noqa: BLE001
        return RemoteCallError(f"{type(exc).__name__}: {exc}")


class RpcClient:
    def __init__(self, conn: Any, default_timeout: float = DEFAULT_TIMEOUT) -> None:
        self.conn, self.default_timeout = conn, default_timeout
        self._lock = threading.Lock()
        self._next = 0

    def call(self, target: str, method: str, *args: Any, timeout: float | None = None, **kwargs: Any) -> Any:
        wait = self.default_timeout if timeout is None else timeout
        with self._lock:  # one request in flight per channel; replies are matched by id
            self._next += 1
            req_id = self._next
            try:
                self.conn.send((req_id, target, method, args, kwargs))
            except (OSError, ValueError) as exc:
                raise RemoteCallError(f"channel closed: {exc}") from exc
            deadline = time.monotonic() + wait
            while True:
                remaining = deadline - time.monotonic()
                try:  # NB: TimeoutError is an OSError, so it must be raised OUTSIDE this handler
                    msg = self.conn.recv() if remaining > 0 and self.conn.poll(remaining) else None
                except (EOFError, OSError) as exc:
                    raise RemoteCallError(f"channel closed: {exc}") from exc
                if msg is None:
                    raise TimeoutError(f"{target}.{method} timed out after {wait:g}s")
                got_id, status, payload = msg
                if got_id != req_id:  # a late reply to an earlier, timed-out call
                    continue
                if status == "ok":
                    return payload
                raise payload


class RemoteProxy:
    """Calls whatever public methods the REAL object had when the child was spawned (so `hasattr` answers truthfully)."""

    def __init__(self, client: RpcClient, target: str, capabilities: set[str]) -> None:
        self._client, self._target, self._caps = client, target, set(capabilities)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_") or name not in self._caps:
            raise AttributeError(name)
        return lambda *a, **k: self._client.call(self._target, name, *a, **k)


class RemoteBroker(Broker):
    def __init__(self, client: RpcClient, capabilities: set[str]) -> None:
        self._client, self._caps = client, set(capabilities)

    def place(self, intent, instrument, ref_price, timeout_s=None) -> OrderResult:
        return self._client.call("broker", "place", intent, instrument, ref_price, timeout_s, timeout=90)

    def cancel(self, order_id: str) -> bool:
        return self._client.call("broker", "cancel", order_id)

    def open_orders(self) -> list[dict]:
        return self._client.call("broker", "open_orders")

    def positions(self) -> dict[str, int]:
        return self._client.call("broker", "positions")

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_") or name not in self._caps:
            raise AttributeError(name)
        return lambda *a, **k: self._client.call("broker", name, *a, **k)


def _public_callables(obj: object) -> list[str]:
    return sorted(n for n in dir(obj) if not n.startswith("_") and callable(getattr(obj, n, None)))


# ---- the child -----------------------------------------------------------------------------------------------------------


class ChildWorker(PaperWorker):
    """A normal PaperWorker whose broker is the parent's, reached over RPC."""

    def __init__(self, deployment: dict[str, Any], *, broker: Broker, **kw: Any) -> None:
        super().__init__(deployment, **kw)
        self._remote_broker = broker

    def _make_broker(self, capital: float, instruments: dict[str, Instrument], feed: Any = None):
        return self._remote_broker


class _ChildControl:
    """What the parent may ask of the child's worker (public methods only)."""

    def __init__(self, worker: ChildWorker, shutdown: threading.Event) -> None:
        self._w, self._shutdown = worker, shutdown

    def pause(self) -> None:
        self._w.pause()

    def resume(self) -> None:
        self._w.resume()

    def stop(self, square_off: bool = True) -> None:
        self._w.stop(square_off)

    def kill(self) -> None:
        self._w.kill()

    def release_kill(self) -> None:
        self._w.release_kill()

    def flatten(self, symbol: str) -> dict[str, Any]:
        return self._w.flatten(symbol)

    def snapshot(self) -> dict[str, Any]:
        return self._w.snapshot()

    def drain_logs(self) -> list[tuple[str, str]]:
        return self._w.drain_logs()

    def status(self) -> dict[str, Any]:
        return {"alive": self._w.alive(), "auth_failed": bool(self._w.auth_failed), "exited_normally": bool(self._w.exited_normally)}

    def shutdown(self) -> None:
        self._shutdown.set()


def _build_clock(spec: dict[str, Any] | None):
    import pandas as pd

    if not spec:
        return None
    if spec.get("kind") == "fixed":
        ts = pd.Timestamp(spec["iso"], tz=spec.get("tz", "Asia/Kolkata"))
        return lambda: ts
    if spec.get("kind") == "ticking":  # deterministic and fast: each call advances `step_s` seconds (tests)
        state = {"t": pd.Timestamp(spec["iso"], tz=spec.get("tz", "Asia/Kolkata"))}
        step = pd.Timedelta(seconds=float(spec.get("step_s", 5)))

        def tick() -> pd.Timestamp:
            now = state["t"]
            state["t"] = now + step
            return now

        return tick
    if spec.get("kind") == "sim_session":  # always-in-session demo clock: 11:00 today + elapsed
        base, t0 = pd.Timestamp.now(tz="Asia/Kolkata").normalize() + pd.Timedelta(hours=11), time.monotonic()
        return lambda: base + pd.Timedelta(seconds=time.monotonic() - t0)
    raise ValueError(f"unknown clock spec {spec!r}")


def _cli() -> None:
    """`python -m algo_dashboard.execution.isolated`: read the spec from stdin, connect back to the parent, run."""
    spec = json.loads(sys.stdin.read())
    for extra in spec.get("extra_sys_path", []):
        if extra not in sys.path:
            sys.path.insert(0, extra)
    key = bytes.fromhex(spec["authkey"])
    rpc = Client(tuple(spec["address"]), authkey=key)
    rpc.send("rpc")
    ctl = Client(tuple(spec["address"]), authkey=key)
    ctl.send("ctl")
    child_main(spec, rpc, ctl)


def child_main(spec: dict[str, Any], rpc_conn: Any, ctl_conn: Any) -> None:
    """Runs the deployment loop in this (child) process."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    client = RpcClient(rpc_conn)
    try:
        strategy_registry.discover()
        for entry in spec.get("plugin_modules", []):  # "pkg.module" (import registers) or "pkg.module:function" (called after import)
            module, _, func = entry.partition(":")
            mod = importlib.import_module(module)
            if func:
                getattr(mod, func)()
        worker = ChildWorker(
            spec["deployment"], db=Database(spec["db_path"]), feed=RemoteProxy(client, "feed", set(spec["feed_caps"])),
            broker=RemoteBroker(client, set(spec["broker_caps"])), journal_root=Path(spec["journal_root"]),
            poll_seconds=spec["poll_seconds"], clock=_build_clock(spec.get("clock_spec")), mode=spec["mode"],
            feed_label=spec.get("feed_label"),
        )
        shutdown = threading.Event()
        ctl = RpcServer(ctl_conn, {"worker": _ChildControl(worker, shutdown)}, name="ctl")
        ctl.start()
        worker.start()
        client.call("parent", "child_ready")
    except BaseException as exc:
        try:
            client.call("parent", "child_failed", f"{type(exc).__name__}: {exc}", timeout=5)
        except Exception:
            logger.exception("could not report the startup failure to the parent")
        raise SystemExit(2) from exc
    parent_pid = spec.get("parent_pid")
    while not shutdown.is_set() and worker.alive():
        if not ctl.is_serving() or (parent_pid is not None and os.getppid() != parent_pid):
            # the parent is gone (crash / hard kill): nobody can place orders for us, so stop quietly and exit
            logger.error("parent process lost; stopping deployment %s", spec["deployment"].get("deployment_id"))
            worker.stop(False)
            ctl.stop()
            return
        time.sleep(0.1)
    try:
        client.call("parent", "child_exit", bool(worker.exited_normally), timeout=5)
    except Exception:  # noqa: BLE001
        logger.warning("could not report the exit status to the parent")
    ctl.stop()


# ---- the parent -----------------------------------------------------------------------------------------------------------


class _ParentHooks:
    def __init__(self) -> None:
        self.ready, self.failed = threading.Event(), threading.Event()
        self.failure = ""
        self.exited_normally = False

    def child_ready(self) -> None:
        self.ready.set()

    def child_failed(self, message: str) -> None:
        self.failure = message
        self.failed.set()

    def child_exit(self, exited_normally: bool) -> None:
        self.exited_normally = bool(exited_normally)


class IsolatedWorker:
    """Same surface as PaperWorker/LiveWorker for DeploymentService, but the loop runs in a child process."""

    def __init__(
        self,
        inner: PaperWorker,
        *,
        db_path: str | Path | None = None,
        plugin_modules: list[str] | tuple[str, ...] = (),
        clock_spec: dict[str, Any] | None = None,
        start_timeout: float = START_TIMEOUT,
        extra_sys_path: list[str] | tuple[str, ...] = (),
    ) -> None:
        self.extra_sys_path = list(extra_sys_path)
        self.inner = inner
        self.d = inner.d
        self.db_path = Path(db_path) if db_path else inner.db.path
        self.plugin_modules, self.clock_spec, self.start_timeout = list(plugin_modules), clock_spec, start_timeout
        self.broker: Broker | None = None
        self._proc: Any = None
        self._rpc_server: RpcServer | None = None
        self._ctl: RpcClient | None = None
        self._hooks = _ParentHooks()

    # -- identity / liveness --------------------------------------------------------------------------------------------

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    @property
    def exit_code(self) -> int | None:
        return self._proc.poll() if self._proc is not None else None

    def alive(self) -> bool:
        return bool(self._proc is not None and self._proc.poll() is None)

    @property
    def exited_normally(self) -> bool:
        return self._hooks.exited_normally

    @property
    def auth_failed(self) -> bool:
        st = self._status()
        return bool(st and st.get("auth_failed"))

    # -- lifecycle ------------------------------------------------------------------------------------------------------------

    def preflight(self) -> list[dict[str, Any]]:
        return self.inner.preflight()

    def start(self) -> None:
        inner = self.inner
        strategy_registry.require(self.d["strategy_id"])  # AppError before any process is spawned
        instruments, missing = inner._resolve_instruments()
        if missing:
            raise AppError(f"unknown instruments: {missing}", error_code="PRECONDITION_FAILED", http_status=412)
        feed = inner.feed(instruments) if callable(inner.feed) and not hasattr(inner.feed, "fetch") else inner.feed
        if feed is None:
            raise AppError("no quote feed available", error_code="PRECONDITION_FAILED", http_status=412)
        self.broker = inner._make_broker(float(self.d["capital"]), instruments, feed)

        key = secrets.token_bytes(32)
        listener = Listener(("127.0.0.1", 0), authkey=key)
        self._hooks = _ParentHooks()
        spec = {
            "deployment": _plain(self.d), "db_path": str(self.db_path), "journal_root": str(inner.journal_root),
            "poll_seconds": inner.poll_seconds, "mode": inner._mode, "feed_label": inner.feed_label,
            "plugin_modules": self.plugin_modules, "clock_spec": self.clock_spec, "parent_pid": os.getpid(),
            "broker_caps": _public_callables(self.broker), "feed_caps": _public_callables(feed),
            "extra_sys_path": self.extra_sys_path, "address": list(listener.address), "authkey": key.hex(),
        }
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "algo_dashboard.execution.isolated"], stdin=subprocess.PIPE, text=True,
            cwd=os.getcwd(),
        )
        assert self._proc.stdin is not None
        self._proc.stdin.write(json.dumps(spec))
        self._proc.stdin.close()
        conns: dict[str, Any] = {}
        accept_deadline = time.monotonic() + self.start_timeout
        listener._listener._socket.settimeout(1.0)  # accept() has no timeout of its own
        while len(conns) < 2:
            if time.monotonic() > accept_deadline or self._proc.poll() is not None:
                listener.close()
                code = self._proc.poll()
                self._abort()
                raise AppError(f"deployment process did not connect (exit code {code})", error_code="PRECONDITION_FAILED", http_status=412)
            try:
                conn = listener.accept()
            except (TimeoutError, OSError):
                continue
            conns[conn.recv()] = conn
        listener.close()
        self._rpc_server = RpcServer(conns["rpc"], {"broker": self.broker, "feed": feed, "parent": self._hooks}, name=f"rpc-{self.d['deployment_id']}")
        self._rpc_server.start()
        self._ctl = RpcClient(conns["ctl"])

        deadline = time.monotonic() + self.start_timeout
        while time.monotonic() < deadline:
            if self._hooks.ready.is_set():
                return
            if self._hooks.failed.is_set():
                self._abort()
                raise AppError(f"deployment process failed to start: {self._hooks.failure}", error_code="PRECONDITION_FAILED", http_status=412)
            if self._proc.poll() is not None:
                code = self._proc.returncode
                self._abort()
                raise AppError(f"deployment process exited during start (code {code})", error_code="PRECONDITION_FAILED", http_status=412)
            time.sleep(0.05)
        self._abort()
        raise AppError(f"deployment process did not start within {self.start_timeout:g}s", error_code="PRECONDITION_FAILED", http_status=412)

    def _abort(self) -> None:
        self.terminate()

    def terminate(self) -> None:
        """Hard stop (tests, failed start, API shutdown): kill the child and close the channels."""
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        for srv in (self._rpc_server,):
            if srv is not None:
                srv.stop()
        self._rpc_server = None

    # -- control (forwarded to the child) ------------------------------------------------------------------------------------

    def _ctl_call(self, method: str, *args: Any, timeout: float = 10.0, default: Any = None) -> Any:
        if self._ctl is None or not self.alive():
            return default
        try:
            return self._ctl.call("worker", method, *args, timeout=timeout)
        except (TimeoutError, RemoteCallError):
            logger.warning("control call %s to %s failed", method, self.d["deployment_id"])
            return default

    def _status(self) -> dict[str, Any] | None:
        return self._ctl_call("status", timeout=2.0, default=None)

    def pause(self) -> None:
        self._ctl_call("pause")

    def resume(self) -> None:
        self._ctl_call("resume")

    def stop(self, square_off: bool = True) -> None:
        self._ctl_call("stop", square_off, timeout=45.0)
        self._ctl_call("shutdown", timeout=5.0)
        if self._proc is not None:
            try:
                self._proc.wait(10)
            except subprocess.TimeoutExpired:
                logger.warning("deployment process %s did not exit after stop; terminating it", self.d["deployment_id"])
        self.terminate()

    def kill(self) -> None:
        self._ctl_call("kill", timeout=30.0)

    def release_kill(self) -> None:
        self._ctl_call("release_kill")

    def flatten(self, symbol: str) -> dict[str, Any]:
        return self._ctl_call("flatten", symbol, timeout=30.0, default={"ok": False, "message": "deployment process is not running"})

    def snapshot(self) -> dict[str, Any]:
        return self._ctl_call("snapshot", timeout=5.0, default={}) or {}

    def drain_logs(self) -> list[tuple[str, str]]:
        return self._ctl_call("drain_logs", timeout=5.0, default=[]) or []


def _plain(d: dict[str, Any]) -> dict[str, Any]:
    """Deployment dict as plain JSON-able data for the spawn boundary."""
    import json

    return json.loads(json.dumps(d, default=str))


def isolate(factory: Callable[[dict[str, Any]], PaperWorker], *, clock_spec: dict[str, Any] | None = None) -> Callable[[dict[str, Any]], IsolatedWorker]:
    """Wrap a worker factory so each deployment runs in its own process."""

    def wrapped(deployment: dict[str, Any]) -> IsolatedWorker:
        return IsolatedWorker(factory(deployment), clock_spec=clock_spec)

    return wrapped


if __name__ == "__main__":
    _cli()
