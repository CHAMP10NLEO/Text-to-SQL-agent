import threading
from typing import Any
from cachetools import TTLCache

class QueryCache:
    """线程安全的自然语言查询TTL缓存（后续可平滑替换为Redis）"""

    def __init__(self, maxsize: int = 256, ttl_seconds: int = 300) -> None:
        self._cache: TTLCache[str, dict[str, Any]] = TTLCache(
            maxsize=maxsize, ttl=ttl_seconds
        )
        self._lock = threading.Lock()

    @staticmethod
    def _normalize_key(question: str) -> str:
        # 统一去掉多余空格和大小写差异，提高缓存命中率
        return " ".join(question.strip().lower().split())

    def get(self, question: str) -> dict[str, Any] | None:
        key = self._normalize_key(question)
        with self._lock:
            return self._cache.get(key)

    def set(self, question: str, payload: dict[str, Any]) -> None:
        key = self._normalize_key(question)
        with self._lock:
            self._cache[key] = payload

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()
