"""
Thread-safe runtime LRU cache with optional TTL.

Scope:
- In-memory per-process cache (worker-local)
- Best-effort optimization only (safe fallback on misses)
"""

from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock
from time import monotonic
from typing import Generic, Optional, TypeVar


K = TypeVar("K")
V = TypeVar("V")


@dataclass
class _CacheEntry(Generic[V]):
    value: V
    expires_at: Optional[float]


class RuntimeLRUCache(Generic[K, V]):
    def __init__(self, max_entries: int = 256, ttl_seconds: Optional[int] = None):
        if max_entries <= 0:
            raise ValueError("max_entries must be > 0")
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds
        self._lock = Lock()
        self._entries: "OrderedDict[K, _CacheEntry[V]]" = OrderedDict()

    def _compute_expiry(self) -> Optional[float]:
        if self.ttl_seconds is None:
            return None
        return monotonic() + float(self.ttl_seconds)

    def _is_expired(self, entry: _CacheEntry[V]) -> bool:
        return entry.expires_at is not None and monotonic() > entry.expires_at

    def get(self, key: K) -> Optional[V]:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None

            if self._is_expired(entry):
                self._entries.pop(key, None)
                return None

            self._entries.move_to_end(key)
            return entry.value

    def set(self, key: K, value: V) -> None:
        with self._lock:
            self._entries[key] = _CacheEntry(value=value, expires_at=self._compute_expiry())
            self._entries.move_to_end(key)

            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    def size(self) -> int:
        with self._lock:
            return len(self._entries)
