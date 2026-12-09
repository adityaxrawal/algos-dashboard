"""M32.20 — the Dhan live market feed client: one WebSocket connection in its own thread (never the API's event loop).

- subscribes its instruments in Quote mode (`RequestCode` 17) in batches of 100 (indices answer with Index packets);
  `set_instruments` applies a new list as subscribe / unsubscribe diffs on the live connection;
- answers pings (the websockets library does) and records when one arrived, for the silent-death check;
- reconnects with jittered exponential backoff from 6 s, and never makes more than 10 connect attempts in a rolling
  minute (Dhan answers HTTP 429 past that, for the whole account);
- Disconnect 805 (too many connections) -> cool down 5 minutes and raise an alert; 807 / 808 / 809 and HTTP 401/403
  (token expired / invalid) -> `waiting_token` with no reconnects until new credentials are stored;
- silent death: no packet and no ping for 30 s, or a wall-clock jump against the monotonic clock (the Mac slept) ->
  drop the connection and reconnect.

Every packet goes to `on_packet(packet, received_at_utc_epoch)`; every state change to `on_event(kind, detail)`.
"""

from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.frames import Opcode
from websockets.sync.client import ClientConnection, connect

from .dhan_probe import parse_packets

logger = logging.getLogger(__name__)

BATCH = 100
QUOTE_MODE = 17
UNSUBSCRIBE_QUOTE = 18
BACKOFF_START_S = 6.0
BACKOFF_MAX_S = 120.0
MAX_CONNECTS_PER_MIN = 10
COOLDOWN_805_S = 300.0
SILENCE_S = 30.0
WALL_JUMP_S = 30.0
TOKEN_REASONS = (807, 808, 809)


def redact(text: str) -> str:
    """The feed URL carries the access token: never let it reach an event, a log or the UI."""
    from ..errors import sanitize_text

    return sanitize_text(re.sub(r"(token=)[^&\s]+", r"\1[REDACTED]", str(text)))


class _Conn(ClientConnection):
    """Notes the time of every server ping (the library still answers it)."""

    last_ping = 0.0

    def process_event(self, event) -> None:  # type: ignore[override]
        if getattr(event, "opcode", None) is Opcode.PING:
            self.last_ping = time.monotonic()
        super().process_event(event)


class ConnectGate:
    """At most `limit` connect attempts in any rolling `window` seconds; `wait_s()` says how long until the next one."""

    def __init__(self, limit: int = MAX_CONNECTS_PER_MIN, window: float = 60.0, clock: Callable[[], float] = time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self.attempts: deque[float] = deque()

    def wait_s(self) -> float:
        now = self.clock()
        while self.attempts and now - self.attempts[0] >= self.window:
            self.attempts.popleft()
        return 0.0 if len(self.attempts) < self.limit else self.window - (now - self.attempts[0])

    def note(self) -> None:
        self.attempts.append(self.clock())


class DhanFeed:
    def __init__(self, url_factory: Callable[[], str], instruments: list[tuple[str, str]], *,
                 on_packet: Callable[[dict[str, Any], float], None], on_event: Callable[[str, dict[str, Any]], None] = lambda k, d: None,
                 credentials_generation: Callable[[], int] = lambda: 0, connect_fn=connect,
                 backoff_start: float = BACKOFF_START_S, backoff_max: float = BACKOFF_MAX_S,
                 cooldown_805: float = COOLDOWN_805_S, silence_s: float = SILENCE_S, wall_jump_s: float = WALL_JUMP_S,
                 gate: ConnectGate | None = None, wall: Callable[[], float] = time.time,
                 monotonic: Callable[[], float] = time.monotonic, rng: random.Random | None = None) -> None:
        self.url_factory = url_factory
        self.instruments = list(dict.fromkeys(instruments))
        self.on_packet, self.on_event = on_packet, on_event
        self.credentials_generation = credentials_generation
        self.connect_fn = connect_fn
        self.backoff_start, self.backoff_max = backoff_start, backoff_max
        self.cooldown_805, self.silence_s, self.wall_jump_s = cooldown_805, silence_s, wall_jump_s
        self.gate = gate or ConnectGate()
        self.wall, self.monotonic = wall, monotonic
        self.rng = rng or random.Random()  # nosec B311 - reconnect-backoff jitter, not security
        self.state = "stopped"
        self._detail: dict[str, Any] = {}
        self.connects = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._ws: Any = None
        self._pending: deque[tuple[str, list[tuple[str, str]]]] = deque()
        self._lock = threading.Lock()

    # ---- control ----------------------------------------------------------------------------------------------------
    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="dhan-feed")
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception as exc:  # noqa: BLE001 - stopping anyway; note why the close failed
                logger.debug("feed close on stop failed: %s", redact(f"{type(exc).__name__}: {exc}"))
        if self._thread is not None:
            self._thread.join(timeout)
        self._set("stopped", {})

    def set_instruments(self, instruments: list[tuple[str, str]]) -> dict[str, int]:
        """Replace the list; the live connection gets the difference (applied by the feed thread)."""
        new = list(dict.fromkeys(instruments))
        with self._lock:
            old = set(self.instruments)
            add = [i for i in new if i not in old]
            drop = [i for i in self.instruments if i not in set(new)]
            self.instruments = new
            if add:
                self._pending.append(("sub", add))
            if drop:
                self._pending.append(("unsub", drop))
        return {"subscribe": len(add), "unsubscribe": len(drop)}

    # ---- internals --------------------------------------------------------------------------------------------------
    def _set(self, state: str, detail: dict[str, Any]) -> None:
        if state != self.state or detail != self._detail:
            self.state, self._detail = state, detail
            self.on_event(state, detail)

    def _send_batches(self, ws, code: int, items: list[tuple[str, str]]) -> None:
        for i in range(0, len(items), BATCH):
            chunk = items[i:i + BATCH]
            ws.send(json.dumps({"RequestCode": code, "InstrumentCount": len(chunk),
                                "InstrumentList": [{"ExchangeSegment": s, "SecurityId": sid} for s, sid in chunk]}))

    def _wait(self, seconds: float) -> bool:
        """Sleep unless stopped; True when stopped."""
        return self._stop.wait(max(0.0, seconds))

    def _run(self) -> None:
        backoff = self.backoff_start
        while not self._stop.is_set():
            gate = self.gate.wait_s()
            if gate > 0:
                self._set("backoff", {"reason": "connect limit", "wait_s": round(gate, 1)})
                if self._wait(gate):
                    break
                continue
            self.gate.note()
            self.connects += 1
            self._set("connecting", {"attempt": self.connects})
            outcome = self._session()
            if self._stop.is_set():
                break
            kind, detail = outcome
            if kind == "token":
                gen = self.credentials_generation()
                self._set("waiting_token", detail)
                while not self._stop.is_set() and self.credentials_generation() == gen:
                    self._wait(1.0)
                backoff = self.backoff_start
                continue
            if kind == "805":
                self._set("cooldown", {**detail, "alert": True, "wait_s": self.cooldown_805})
                if self._wait(self.cooldown_805):
                    break
                backoff = self.backoff_start
                continue
            if kind == "was_up":
                backoff = self.backoff_start
            delay = backoff * self.rng.uniform(0.8, 1.2)
            self._set("backoff", {**detail, "wait_s": round(delay, 2)})
            if self._wait(delay):
                break
            backoff = min(self.backoff_max, backoff * 2)

    def _session(self) -> tuple[str, dict[str, Any]]:
        try:
            ws = self.connect_fn(self.url_factory(), open_timeout=10, max_size=None, ping_interval=None,
                                 create_connection=_Conn)
        except InvalidStatus as exc:
            status = exc.response.status_code
            if status in (401, 403):
                return "token", {"reason": f"HTTP {status}"}
            return "error", {"reason": f"HTTP {status}"}
        except Exception as exc:  # noqa: BLE001 - any connect failure is retried with backoff
            return "error", {"reason": redact(f"{type(exc).__name__}: {exc}")}
        with ws:
            return self._listen(ws)

    def _listen(self, ws) -> tuple[str, dict[str, Any]]:
        self._ws = ws
        up = False
        try:
            with self._lock:
                items = list(self.instruments)
                self._pending.clear()
            self._send_batches(ws, QUOTE_MODE, items)
            up = True
            self._set("connected", {"instruments": len(items)})
            last_activity = self.monotonic()
            last_wall, last_mono = self.wall(), self.monotonic()
            while not self._stop.is_set():
                with self._lock:
                    ops = list(self._pending)
                    self._pending.clear()
                for op, its in ops:
                    self._send_batches(ws, QUOTE_MODE if op == "sub" else UNSUBSCRIBE_QUOTE, its)
                try:
                    msg = ws.recv(timeout=1.0)
                except TimeoutError:
                    msg = None
                rx_wall, rx_mono = self.wall(), self.monotonic()
                if (rx_wall - last_wall) - (rx_mono - last_mono) > self.wall_jump_s:
                    return ("was_up" if up else "error"), {"reason": "clock jump (sleep / wake)"}
                last_wall, last_mono = rx_wall, rx_mono
                if getattr(ws, "last_ping", 0.0) and ws.last_ping > last_activity:
                    last_activity = ws.last_ping
                if msg is None:
                    if self.monotonic() - last_activity > self.silence_s:
                        return ("was_up" if up else "error"), {"reason": f"no packet or ping for {self.silence_s:g}s"}
                    continue
                if isinstance(msg, str):
                    continue
                last_activity = rx_mono
                for p in parse_packets(msg):
                    if p["type"] == "disconnect":
                        reason = int(p.get("reason") or 0)
                        if reason == 805:
                            return "805", {"reason": 805}
                        if reason in TOKEN_REASONS:
                            return "token", {"reason": reason}
                        return ("was_up" if up else "error"), {"reason": reason}
                    try:
                        self.on_packet(p, rx_wall)
                    except Exception:
                        logger.exception("feed consumer failed on a packet")
            return "stopped", {}
        except ConnectionClosed as exc:
            return ("was_up" if up else "error"), {"reason": redact(f"closed: {exc}")}
        finally:
            self._ws = None
