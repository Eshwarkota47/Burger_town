import threading
import time
from collections import OrderedDict
from typing import Any, Callable


class SingleFlightLRUCache:
    """Thread-safe bounded LRU cache with single-flight coalescing and hit/miss stats."""

    def __init__(self, name: str, maxsize: int = 256):
        self.name = name
        self.maxsize = maxsize
        self._lock = threading.RLock()
        self._data: OrderedDict[Any, Any] = OrderedDict()
        self._inflight: dict[Any, dict] = {}
        self.hits = 0
        self.misses = 0
        self.coalesced = 0
        self.evictions = 0
        self.last_compute_ms = 0.0
        self.total_compute_ms = 0.0

    def get_or_compute(self, key: Any, compute_fn: Callable[[], Any]) -> tuple[Any, bool]:
        """Return (value, cache_hit). Concurrent misses on the same key share one computation."""
        leader = False
        flight = None
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                self.hits += 1
                return self._data[key], True
            flight = self._inflight.get(key)
            if flight is None:
                flight = {"event": threading.Event(), "value": None, "error": None}
                self._inflight[key] = flight
                self.misses += 1
                leader = True
            else:
                self.coalesced += 1

        if not leader:
            flight["event"].wait()
            if flight["error"] is not None:
                raise flight["error"]
            return flight["value"], True

        t0 = time.perf_counter()
        try:
            value = compute_fn()
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            with self._lock:
                self.last_compute_ms = round(elapsed_ms, 2)
                self.total_compute_ms += elapsed_ms
                self._data[key] = value
                self._data.move_to_end(key)
                while len(self._data) > self.maxsize:
                    self._data.popitem(last=False)
                    self.evictions += 1
                flight["value"] = value
                self._inflight.pop(key, None)
                flight["event"].set()
            return value, False
        except BaseException as exc:
            with self._lock:
                flight["error"] = exc
                self._inflight.pop(key, None)
                flight["event"].set()
            raise

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self.hits = 0
            self.misses = 0
            self.coalesced = 0
            self.evictions = 0
            self.last_compute_ms = 0.0
            self.total_compute_ms = 0.0

    def stats(self) -> dict:
        with self._lock:
            total = self.hits + self.misses + self.coalesced
            hit_rate = round((self.hits + self.coalesced) / total, 4) if total else 0.0
            avg_ms = round(self.total_compute_ms / self.misses, 2) if self.misses else 0.0
            return {
                "name": self.name,
                "size": len(self._data),
                "maxsize": self.maxsize,
                "hits": self.hits,
                "misses": self.misses,
                "coalesced": self.coalesced,
                "evictions": self.evictions,
                "hit_rate": hit_rate,
                "avg_compute_ms": avg_ms,
                "last_compute_ms": self.last_compute_ms,
            }
