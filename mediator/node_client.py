"""
Transport to the remote agency nodes.

Everything that makes federation over a tunnel expensive is handled here, in
one place, so the wrappers stay about data and not about plumbing:

  * one pooled, keep-alive session per node, so a request does not pay for a
    fresh TCP and TLS handshake every time (over a free tunnel that handshake
    costs more than the query);
  * a batch key-lookup call, so one page of vehicles costs one request per
    source instead of one request per vehicle per source;
  * fast-fail timeouts and a circuit breaker, so one unreachable node cannot
    make every subsequent lookup wait for its own timeout;
  * per-node timing and call counts, which the UI shows as the federation trace.

An important semantic lives here too. A node that answers "no rows" is evidence
that the agency holds no record. A node that cannot be reached is not evidence
of anything. Every failure path in this module raises NodeUnreachable so the
wrapper reports `unavailable`; none of them returns an empty list.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, List, Optional

import requests
from requests.adapters import HTTPAdapter

try:                                        # urllib3 v1 and v2 differ here
    from urllib3.util.retry import Retry
except Exception:                           # pragma: no cover
    Retry = None


class NodeUnreachable(ConnectionError):
    """The node could not be reached, or answered in a way we cannot trust.

    Distinct from "the node answered and holds nothing", which is a normal
    empty result and must never be produced by an error path.
    """


# Connect fast (a dead tunnel refuses or hangs immediately), but allow a remote
# query itself some room: a batch fetch does real work on the far side.
CONNECT_TIMEOUT = float(os.environ.get("NODE_CONNECT_TIMEOUT", "4"))
READ_TIMEOUT = float(os.environ.get("NODE_READ_TIMEOUT", "10"))
# A batch lookup that misses the first deadline over a congested tunnel often
# arrives on a second, more patient try.
RETRY_READ_TIMEOUT = float(os.environ.get("NODE_RETRY_READ_TIMEOUT", "25"))
# After this many consecutive failures the node is considered down and calls
# fail immediately, until the cooldown expires and one probe is allowed through.
# Three, not two: a free tunnel stalls for a few seconds now and then, and two
# unlucky probes in a row should not mark a node down that is still answering.
BREAKER_THRESHOLD = int(os.environ.get("NODE_BREAKER_THRESHOLD", "3"))
BREAKER_COOLDOWN = float(os.environ.get("NODE_BREAKER_COOLDOWN", "20"))
# How recently a node must have answered for us to still treat its recorded
# absences as evidence. Short, so a node that drops off is noticed on the next
# query; the probe runs inside the parallel dispatch, so it costs no extra
# wall-clock time when the other sources are being queried anyway.
LIVENESS_MAX_AGE = float(os.environ.get("NODE_LIVENESS_MAX_AGE", "1.0"))
# Identifiers per batch request. A page of 1000 vehicles goes out as four
# parallel requests of about 5 KB each rather than one of 20 KB.
FETCH_CHUNK = int(os.environ.get("NODE_FETCH_CHUNK", "300"))


class NodeClient:
    """One client per remote source."""

    def __init__(self, source: str, base_url: str, token: Optional[str] = None):
        self.source = source
        self.base_url = base_url.rstrip("/")
        self.token = token or os.environ.get(f"{source.upper()}_NODE_TOKEN") or None

        self._session = requests.Session()
        adapter_kwargs: Dict[str, Any] = {"pool_connections": 4, "pool_maxsize": 10}
        if Retry is not None:
            # Retry only the transient network faults, and only for idempotent
            # reads; a retried INSERT would duplicate a row.
            adapter_kwargs["max_retries"] = Retry(
                total=1, connect=1, read=0, status=0, backoff_factor=0.3,
                allowed_methods=frozenset(["GET"]))
        adapter = HTTPAdapter(**adapter_kwargs)
        self._session.mount("http://", adapter)
        self._session.mount("https://", adapter)
        self._session.headers.update({
            "Connection": "keep-alive",
            "Accept-Encoding": "gzip",
            "User-Agent": "iia-mediator/2.0",
            # LocalTunnel shows browsers an interstitial page; this skips it.
            "bypass-tunnel-reminder": "1",
        })

        self._lock = threading.Lock()
        self._fail_streak = 0
        self._open_until = 0.0
        self._last_ok = 0.0
        self.stats = {"calls": 0, "failures": 0, "total_ms": 0.0,
                      "last_error": None, "last_ms": None}

    # -- breaker ------------------------------------------------------
    def _check_breaker(self):
        with self._lock:
            if self._open_until and time.monotonic() < self._open_until:
                remaining = round(self._open_until - time.monotonic(), 1)
                raise NodeUnreachable(
                    f"{self.source} node marked down after {self._fail_streak} "
                    f"consecutive failures; retrying in {remaining}s "
                    f"(last error: {self.stats['last_error']})")

    def _record(self, ok: bool, ms: float, error: Optional[str] = None):
        with self._lock:
            self.stats["calls"] += 1
            self.stats["total_ms"] += ms
            self.stats["last_ms"] = round(ms, 1)
            if ok:
                self._fail_streak = 0
                self._open_until = 0.0
                self._last_ok = time.monotonic()
            else:
                self.stats["failures"] += 1
                self.stats["last_error"] = error
                self._fail_streak += 1
                if self._fail_streak >= BREAKER_THRESHOLD:
                    self._open_until = time.monotonic() + BREAKER_COOLDOWN

    # -- transport ----------------------------------------------------
    def _call(self, method: str, path: str, payload: Optional[dict] = None,
              authed: bool = False, timeout: Optional[tuple] = None, force: bool = False) -> dict:
        if not force:
            self._check_breaker()
        headers = {"X-Node-Token": self.token} if (authed and self.token) else None
        started = time.perf_counter()
        try:
            resp = self._session.request(
                method, f"{self.base_url}{path}", json=payload, headers=headers,
                timeout=timeout or (CONNECT_TIMEOUT, READ_TIMEOUT))
            ms = (time.perf_counter() - started) * 1000
            if resp.status_code >= 500:
                self._record(False, ms, f"HTTP {resp.status_code}")
                raise NodeUnreachable(
                    f"{self.source} node returned HTTP {resp.status_code}")
            try:
                data = resp.json()
            except ValueError:
                self._record(False, ms, "non-JSON response")
                raise NodeUnreachable(
                    f"{self.source} node returned a page instead of JSON "
                    f"(a tunnel service may be answering in front of it)")
            self._record(True, ms)
            return data
        except NodeUnreachable:
            raise
        except requests.RequestException as exc:
            ms = (time.perf_counter() - started) * 1000
            self._record(False, ms, f"{type(exc).__name__}")
            err = NodeUnreachable(f"{self.source} node unreachable: {exc}")
            # A timeout means the link is stalled; retrying it just waits again.
            err.timed_out = isinstance(exc, requests.Timeout)
            raise err from exc

    # -- operations ---------------------------------------------------
    def fetch(self, table: str, column: str, values: List[Any],
              timeout: Optional[tuple] = None, force: bool = False) -> List[dict]:
        """Batch key lookup: every raw identifier for a page, in one request."""
        if not values:
            return []
        data = self._call("POST", "/fetch",
                          {"table": table, "column": column, "values": list(values)},
                          timeout=timeout, force=force)
        if not data.get("success"):
            # The node answered but could not run the lookup -- a schema
            # mismatch, say. That is a failure, not an empty agency register.
            raise NodeUnreachable(
                f"{self.source} node rejected the lookup: {data.get('error')}")
        return data.get("rows", [])

    def fetch_many(self, table: str, column: str, values: List[Any],
                   chunk_size: int = FETCH_CHUNK, workers: int = 4) -> List[dict]:
        """The batch lookup for a whole page, split into a few parallel chunks.

        Smaller requests ride out a congested tunnel better than one large one,
        and each chunk is retried once (a /fetch is a read, so a retry is
        safe). If a chunk still fails the whole lookup fails: the caller then
        treats the agency as unavailable for this page. It must never fall
        back to one request per vehicle -- over a tunnel that turns one failed
        call into a thousand slow ones.

        A node already marked down fails here at once, before any chunk is
        sent. Otherwise a chunk that times out or loses its connection gets
        one more, more patient try (RETRY_READ_TIMEOUT). That retry skips the
        breaker: the chunks of this same page, stalled together by a slow
        tunnel, may have tripped it a moment ago, and a page lost to one stall
        is what made the dashboard report a node that was still answering.
        """
        values = list(dict.fromkeys(values))
        if not values:
            return []
        self._check_breaker()
        chunks = [values[i:i + chunk_size] for i in range(0, len(values), chunk_size)]

        def one(chunk):
            try:
                return self.fetch(table, column, chunk)
            except NodeUnreachable:
                return self.fetch(table, column, chunk, force=True,
                                  timeout=(CONNECT_TIMEOUT, RETRY_READ_TIMEOUT))

        if len(chunks) == 1:
            return one(chunks[0])
        from concurrent.futures import ThreadPoolExecutor
        rows: List[dict] = []
        with ThreadPoolExecutor(max_workers=min(workers, len(chunks)),
                                thread_name_prefix=f"fetch-{self.source}") as pool:
            for part in pool.map(one, chunks):
                rows.extend(part)
        return rows

    def sql(self, query: str, params: Optional[dict] = None,
            write: bool = False) -> dict:
        data = self._call("POST", "/sql", {"query": query, "params": params or {}},
                          authed=write)
        if not data.get("success"):
            raise NodeUnreachable(
                f"{self.source} node rejected the query: {data.get('error')}")
        return data

    def schema(self) -> dict:
        return self._call("GET", "/schema")

    def health(self, timeout: Optional[tuple] = None) -> dict:
        return self._call("GET", "/health",
                          timeout=timeout or (CONNECT_TIMEOUT, min(READ_TIMEOUT, 8)))

    def is_live(self, max_age: float = LIVENESS_MAX_AGE) -> bool:
        """Is this node answering right now?

        Needed because the linkage index is a snapshot taken at startup. When
        it records that an agency holds nothing for a vehicle, that is only
        evidence while the agency is still reachable -- otherwise the mediator
        would report 'no policy on record' using a memory of a node that has
        since gone offline. A recent successful call counts as proof of life,
        so a healthy node costs at most one extra ping every `max_age` seconds,
        and that ping runs concurrently with the other sources' queries.
        """
        with self._lock:
            if self._open_until and time.monotonic() < self._open_until:
                return False
            if self._last_ok and (time.monotonic() - self._last_ok) < max_age:
                return True
        try:
            self.health()
            return True
        except NodeUnreachable:
            return False

    def snapshot(self) -> dict:
        """What the UI shows for this node."""
        with self._lock:
            calls = self.stats["calls"]
            down = bool(self._open_until and time.monotonic() < self._open_until)
            return {
                "source": self.source,
                "url": self.base_url,
                "calls": calls,
                "failures": self.stats["failures"],
                "avg_ms": round(self.stats["total_ms"] / calls, 1) if calls else None,
                "last_ms": self.stats["last_ms"],
                "last_error": self.stats["last_error"],
                "circuit_open": down,
            }

    def close(self):
        try:
            self._session.close()
        except Exception:                                   # noqa: BLE001
            pass


_CLIENTS: Dict[str, NodeClient] = {}
_CLIENTS_LOCK = threading.Lock()


def client_for(source: str) -> Optional[NodeClient]:
    """The client for a source, or None when that source is held locally.

    Clients are cached per process so the pooled connections -- and the
    breaker state -- survive a mediator rebuild.
    """
    url = os.environ.get(f"{source.upper()}_NODE_URL", "").strip()
    if not url:
        return None
    with _CLIENTS_LOCK:
        existing = _CLIENTS.get(source)
        if existing is not None and existing.base_url == url.rstrip("/"):
            return existing
        if existing is not None:
            existing.close()
        _CLIENTS[source] = NodeClient(source, url)
        return _CLIENTS[source]


def all_clients() -> Dict[str, NodeClient]:
    with _CLIENTS_LOCK:
        return dict(_CLIENTS)


def reset_clients():
    with _CLIENTS_LOCK:
        for c in _CLIENTS.values():
            c.close()
        _CLIENTS.clear()
