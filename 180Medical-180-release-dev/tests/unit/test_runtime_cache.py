"""Unit tests for in-memory LRU cache."""
import time

import pytest

from app.services.runtime_cache import RuntimeLRUCache


@pytest.mark.unit
class TestRuntimeLRUCache:
    def test_set_and_get(self):
        cache = RuntimeLRUCache[str, int](max_entries=10)
        cache.set("a", 1)
        assert cache.get("a") == 1

    def test_missing_key_returns_none(self):
        cache = RuntimeLRUCache[str, int]()
        assert cache.get("missing") is None

    def test_ttl_expiry(self):
        cache = RuntimeLRUCache[str, int](max_entries=10, ttl_seconds=1)
        cache.set("k", 99)
        assert cache.get("k") == 99
        time.sleep(1.1)
        assert cache.get("k") is None

    def test_lru_eviction(self):
        cache = RuntimeLRUCache[str, int](max_entries=2)
        cache.set("a", 1)
        cache.set("b", 2)
        cache.get("a")
        cache.set("c", 3)
        assert cache.get("b") is None
        assert cache.get("a") == 1
        assert cache.get("c") == 3

    def test_invalid_max_entries(self):
        with pytest.raises(ValueError, match="max_entries"):
            RuntimeLRUCache(max_entries=0)

    def test_size(self):
        cache = RuntimeLRUCache[str, int](max_entries=5)
        cache.set("x", 1)
        assert cache.size() == 1
