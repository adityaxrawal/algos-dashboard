"""M32.19 — a fake Dhan live market feed (WebSocket, binary packets) for every Phase 3 test.

Speaks the layout `data/dhan_probe.py` decodes (8-byte little-endian header: response code, message length, exchange
segment, security id; Quote = code 4, Index = 1, Ticker = 2, Prev close = 6, Market status = 7, Disconnect = 50), so the
fake and the parser check each other. Scriptable:

- auth: the `token` query parameter must be the current token, else a Disconnect 807 packet and close;
- more than `max_connects_per_min` connects in a rolling minute -> HTTP 429 at the handshake;
- subscribe JSON `{"RequestCode": 15|17|21, "InstrumentCount": n, "InstrumentList": [...]}` (n <= 100, else the request
  is recorded in `errors` and ignored); every subscribed instrument gets a Prev close packet and, if scripted in
  `snapshots`, one snapshot packet (e.g. an LTT from before the session);
- `push_quote` / `push_index` / `push_market_status` send to every connection subscribed to the instrument;
- `disconnect(805)` / `expire_token()` (807) send a Disconnect packet then close; `drop()` cuts the TCP connection with
  no close frame; `go_silent()` stops packets and pings while keeping the socket open (silent death);
- pings come from the fake's own timer (`ping_every`), so they can be stopped.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from collections import deque
from http import HTTPStatus
from typing import Any, Self
from urllib.parse import parse_qs, urlparse

from websockets.sync.server import ServerConnection, serve

from ..data.dhan_probe import _DISC, _PREV, _QUOTE, _TICK, HEADER, SEGMENT_CODES

QUOTE, INDEX, TICKER, PREV_CLOSE, MARKET_STATUS, DISCONNECT = 4, 1, 2, 6, 7, 50
SUBSCRIBE_CODES = {15: "ticker", 17: "quote", 21: "full"}
UNSUBSCRIBE_CODES = {16: "ticker", 18: "quote", 22: "full"}


def _header(code: int, size: int, segment: str, security_id: str | int) -> bytes:
    return HEADER.pack(code, size, SEGMENT_CODES.get(segment, 1), int(security_id))


def quote_packet(security_id: str | int, *, ltp: float, ltt: int, volume: int, ltq: int = 1, atp: float | None = None,
                 open: float | None = None, high: float | None = None, low: float | None = None,
                 close: float = 0.0, total_sell_qty: int = 0, total_buy_qty: int = 0, segment: str = "NSE_EQ") -> bytes:
    body = _QUOTE.pack(ltp, ltq, int(ltt), atp if atp is not None else ltp, int(volume), total_sell_qty, total_buy_qty,
                       open if open is not None else ltp, close, high if high is not None else ltp,
                       low if low is not None else ltp)
    return _header(QUOTE, HEADER.size + _QUOTE.size, segment, security_id) + body


def index_packet(security_id: str | int, *, ltp: float, ltt: int, segment: str = "IDX_I", code: int = INDEX) -> bytes:
    return _header(code, HEADER.size + _TICK.size, segment, security_id) + _TICK.pack(ltp, int(ltt))


def prev_close_packet(security_id: str | int, *, prev_close: float, prev_oi: int = 0, segment: str = "NSE_EQ") -> bytes:
    return _header(PREV_CLOSE, HEADER.size + _PREV.size, segment, security_id) + _PREV.pack(prev_close, prev_oi)


def market_status_packet(segment: str = "NSE_EQ") -> bytes:
    return _header(MARKET_STATUS, HEADER.size, segment, 0)


def disconnect_packet(reason: int) -> bytes:
    return _header(DISCONNECT, HEADER.size + _DISC.size, "NSE_EQ", 0) + _DISC.pack(reason)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeDhanFeed:
    def __init__(self, *, token: str = "fake-jwt-token", client_id: str = "1000000001", ping_every: float | None = 10.0,
                 max_connects_per_min: int = 10, clock=time.monotonic) -> None:
        self.token, self.client_id = token, client_id
        self.ping_every = ping_every
        self.max_connects_per_min = max_connects_per_min
        self.clock = clock
        self.port = _free_port()
        self.snapshots: dict[tuple[str, str], bytes] = {}
        self.prev_close: dict[tuple[str, str], float] = {}
        self.requests: list[dict[str, Any]] = []
        self.errors: list[str] = []
        self.connects: list[float] = []
        self.rejected = 0
        self.pings_sent = 0
        self._recent: deque[float] = deque()
        self._conns: dict[int, ServerConnection] = {}
        self._subs: dict[int, set[tuple[str, str]]] = {}
        self._lock = threading.Lock()
        self._silent = threading.Event()
        self._stop = threading.Event()
        self._server = None
        self._threads: list[threading.Thread] = []

    # ---- lifecycle --------------------------------------------------------------------------------------------------
    def url(self, token: str | None = None) -> str:
        return (f"ws://127.0.0.1:{self.port}/?version=2&token={token or self.token}&clientId={self.client_id}"
                "&authType=2")

    def start(self) -> Self:
        self._server = serve(self._handle, "127.0.0.1", self.port, process_request=self._gate, ping_interval=None,
                             max_size=None)
        t = threading.Thread(target=self._server.serve_forever, daemon=True, name="fake-dhan-feed")
        t.start()
        self._threads.append(t)
        if self.ping_every:
            p = threading.Thread(target=self._pinger, daemon=True, name="fake-dhan-feed-ping")
            p.start()
            self._threads.append(p)
        return self

    def stop(self) -> None:
        self._stop.set()
        for conn in self.connections():
            try:
                conn.close()
            except Exception:  # noqa: BLE001,S110 - teardown of a fake
                pass
        if self._server is not None:
            self._server.shutdown()

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.stop()

    # ---- handshake + session ----------------------------------------------------------------------------------------
    def _gate(self, connection: ServerConnection, request):
        now = self.clock()
        with self._lock:
            while self._recent and now - self._recent[0] > 60:
                self._recent.popleft()
            if len(self._recent) >= self.max_connects_per_min:
                self.rejected += 1
                return connection.respond(HTTPStatus.TOO_MANY_REQUESTS, "Too many connection requests\n")
            self._recent.append(now)
            self.connects.append(now)
        return None

    def _handle(self, conn: ServerConnection) -> None:
        q = parse_qs(urlparse(conn.request.path).query)
        if (q.get("token") or [""])[0] != self.token:
            conn.send(disconnect_packet(807))
            conn.close()
            return
        key = id(conn)
        with self._lock:
            self._conns[key] = conn
            self._subs[key] = set()
        try:
            for msg in conn:
                if isinstance(msg, bytes):
                    continue
                self._on_request(key, conn, json.loads(msg))
        except Exception:  # noqa: BLE001,S110 - a dropped client ends its session
            pass
        finally:
            with self._lock:
                self._conns.pop(key, None)
                self._subs.pop(key, None)

    def _on_request(self, key: int, conn: ServerConnection, req: dict[str, Any]) -> None:
        self.requests.append(req)
        code = int(req.get("RequestCode", 0))
        items = [(str(i.get("ExchangeSegment")), str(i.get("SecurityId"))) for i in req.get("InstrumentList") or []]
        if (code in SUBSCRIBE_CODES or code in UNSUBSCRIBE_CODES) and (
                len(items) > 100 or int(req.get("InstrumentCount", len(items))) != len(items)):
            self.errors.append(f"bad batch: {len(items)} instruments, count {req.get('InstrumentCount')}")
            return
        if code in SUBSCRIBE_CODES:
            with self._lock:
                self._subs[key].update(items)
            for seg, sid in items:
                if self._silent.is_set():
                    break
                pc = self.prev_close.get((seg, sid))
                if pc is not None:
                    conn.send(prev_close_packet(sid, prev_close=pc, segment=seg))
                snap = self.snapshots.get((seg, sid))
                if snap is not None:
                    conn.send(snap)
        elif code in UNSUBSCRIBE_CODES:
            with self._lock:
                self._subs[key].difference_update(items)
        elif code == 12:
            conn.close()

    def _pinger(self) -> None:
        while not self._stop.wait(self.ping_every):
            if self._silent.is_set():
                continue
            for conn in self.connections():
                try:
                    conn.ping()
                    self.pings_sent += 1
                except Exception:  # noqa: BLE001,S110 - a closing connection
                    pass

    # ---- script -----------------------------------------------------------------------------------------------------
    def connections(self) -> list[ServerConnection]:
        with self._lock:
            return list(self._conns.values())

    def subscribed(self) -> set[tuple[str, str]]:
        with self._lock:
            return set().union(*self._subs.values()) if self._subs else set()

    def wait_for(self, predicate, timeout: float = 5.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if predicate():
                return True
            time.sleep(0.01)
        return predicate()

    def send(self, packet: bytes, segment: str, security_id: str | int) -> int:
        """Send one packet to every connection subscribed to (segment, security id); returns how many got it."""
        if self._silent.is_set():
            return 0
        key = (segment, str(security_id))
        with self._lock:
            targets = [self._conns[k] for k, subs in self._subs.items() if key in subs and k in self._conns]
        sent = 0
        for conn in targets:
            try:
                conn.send(packet)
                sent += 1
            except Exception:  # noqa: BLE001,S110 - a closing connection
                pass
        return sent

    def push_quote(self, security_id: str | int, *, segment: str = "NSE_EQ", **kw: Any) -> int:
        return self.send(quote_packet(security_id, segment=segment, **kw), segment, security_id)

    def push_index(self, security_id: str | int, *, ltp: float, ltt: int, segment: str = "IDX_I") -> int:
        return self.send(index_packet(security_id, ltp=ltp, ltt=ltt, segment=segment), segment, security_id)

    def push_market_status(self, segment: str = "NSE_EQ") -> None:
        for conn in self.connections():
            try:
                conn.send(market_status_packet(segment))
            except Exception:  # noqa: BLE001,S110 - a closing connection
                pass

    def disconnect(self, reason: int) -> None:
        """A Disconnect packet (805 too many connections, 807 token expired, ...) and a close, on every connection."""
        for conn in self.connections():
            try:
                conn.send(disconnect_packet(reason))
                conn.close()
            except Exception:  # noqa: BLE001,S110 - a closing connection
                pass

    def expire_token(self, new_token: str | None = None) -> None:
        """807 now; later connects need `new_token` (none works until it is set)."""
        self.token = new_token or f"expired-{time.monotonic_ns()}"
        self.disconnect(807)

    def drop(self) -> None:
        """Cut every TCP connection with no close frame (a network drop)."""
        for conn in self.connections():
            try:
                conn.socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def go_silent(self) -> None:
        self._silent.set()

    def wake(self) -> None:
        self._silent.clear()
