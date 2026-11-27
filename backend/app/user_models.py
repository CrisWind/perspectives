"""Validation for user-supplied model connections.

Only preconfigured provider origins are accepted; credentials are never persisted here.
"""
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from threading import RLock
import secrets
import hmac
import time

from .llm import KNOWN


@dataclass(repr=False)
class UserModel:
    provider: str
    model: str
    api_key: str = field(repr=False)

    def endpoint(self) -> str:
        if self.provider not in KNOWN:
            raise ValueError('不支持的模型服务商')
        if not self.model.strip() or len(self.model) > 160:
            raise ValueError('请填写模型名称')
        if not self.api_key or len(self.api_key) > 512 or any(not 33 <= ord(c) <= 126 for c in self.api_key):
            raise ValueError('密钥格式无效')
        base = KNOWN[self.provider][0]
        if urlsplit(base).scheme != 'https':
            raise ValueError('模型服务必须使用 HTTPS')
        return base.rstrip('/') + '/chat/completions'


class SessionModelVault:
    """Short-lived credentials, isolated by session and a separate capability token."""
    def __init__(self, ttl_seconds: int = 3600, max_sessions: int = 1000):
        self.ttl_seconds = ttl_seconds
        self.max_sessions = max_sessions
        self._items = {}
        self._lock = RLock()

    def put(self, session_id: str, model: UserModel) -> str:
        model.endpoint()
        token = secrets.token_urlsafe(32)
        now = time.monotonic()
        with self._lock:
            self._items = {k: v for k, v in self._items.items() if v[0] > now}
            if session_id not in self._items and len(self._items) >= self.max_sessions:
                raise ValueError('自带模型会话过多，请稍后重试')
            self._items[session_id] = (now + self.ttl_seconds, token, model)
        return token

    def get(self, session_id: str, token: str) -> UserModel | None:
        item = self.current(session_id)
        return item[1] if item and hmac.compare_digest(item[0], token or '') else None

    def current(self, session_id: str) -> tuple[str, UserModel] | None:
        with self._lock:
            item = self._items.get(session_id)
            if not item:
                return None
            if item[0] <= time.monotonic():
                self._items.pop(session_id, None)
                return None
            return item[1], item[2]

    def connections(self, owner: str) -> dict[str, tuple[str, UserModel]]:
        with self._lock:
            prefix = owner + ':'
            keys = [key for key in self._items if key == owner or key.startswith(prefix)]
            return {('default' if key == owner else key[len(prefix):]): item
                    for key in keys if (item := self.current(key))}

    @staticmethod
    def key(owner: str, connection_id: str) -> str:
        return owner if connection_id == 'default' else owner + ':' + connection_id

    def discard(self, session_id: str, revision: str | None = None) -> None:
        with self._lock:
            item = self._items.get(session_id)
            if item and (revision is None or item[1] == revision):
                self._items.pop(session_id, None)
