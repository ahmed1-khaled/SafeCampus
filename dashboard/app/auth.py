"""Separate credentials for intake, video health and human reviewers.

Sessions and auth rate-limit buckets are stored in process memory, which assumes
a single worker process (--workers 1). Scaling to multiple workers or instances
requires moving both stores to a shared backend such as Redis.
"""

import math
import secrets
import threading
import time
from dataclasses import dataclass

from fastapi import HTTPException, Request, Security
from fastapi.security import APIKeyHeader

from .config import Settings

HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)
COOKIE = "sc_review"
SESSION_TTL = 8 * 3600
TICKET_TTL = 90
MAX_LIMITER_BUCKETS = 4096


@dataclass(frozen=True)
class Principal:
    role: str
    code: str = ""


@dataclass
class _FailureBucket:
    count: int
    window_ends: float
    blocked_until: float = 0.0


def _client_id(request: Request | None) -> str:
    if request is not None and request.client and request.client.host:
        return request.client.host
    return "local"


class Access:
    def __init__(self, cfg: Settings, ticket: str | None):
        self._keys = [(cfg.policy_key, Principal("policy")), (cfg.stream_key, Principal("stream"))]
        self._keys.extend((key, Principal("reviewer", code)) for code, key in cfg.reviewers.items())
        self._ticket = ticket
        self._expires: float | None = None
        self._default = next(iter(cfg.reviewers))
        self._sessions: dict[str, tuple[float, Principal]] = {}
        self._failures: dict[tuple[str, str], _FailureBucket] = {}
        self._max_failures = cfg.auth_max_failures
        self._window_seconds = cfg.auth_window_seconds
        self._block_seconds = cfg.auth_block_seconds
        self._lock = threading.Lock()

    def activate_ticket(self) -> None:
        with self._lock:
            if self._ticket and self._expires is None:
                self._expires = time.monotonic() + TICKET_TTL

    def prune_expired(self, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else now
        with self._lock:
            self._prune_locked(ts)

    def _prune_locked(self, now: float) -> None:
        self._sessions = {k: v for k, v in self._sessions.items() if v[0] > now}
        self._failures = {
            k: b
            for k, b in self._failures.items()
            if b.blocked_until > now or b.window_ends > now
        }

    def _check_limit_locked(self, scope: str, client_id: str, now: float) -> None:
        bucket = self._failures.get((scope, client_id))
        if bucket and bucket.blocked_until > now:
            retry_after = max(1, math.ceil(bucket.blocked_until - now))
            raise HTTPException(
                429, "rate_limited", headers={"Retry-After": str(retry_after)}
            )

    def _record_failure_locked(self, scope: str, client_id: str, now: float) -> None:
        key = (scope, client_id)
        bucket = self._failures.get(key)
        if bucket is None or (bucket.window_ends <= now and bucket.blocked_until <= now):
            if key not in self._failures and len(self._failures) >= MAX_LIMITER_BUCKETS:
                self._prune_locked(now)
                if len(self._failures) >= MAX_LIMITER_BUCKETS:
                    oldest = min(self._failures, key=lambda item: self._failures[item].window_ends)
                    del self._failures[oldest]
            bucket = _FailureBucket(count=1, window_ends=now + self._window_seconds)
            self._failures[key] = bucket
        else:
            bucket.count += 1
        if bucket.count >= self._max_failures:
            bucket.blocked_until = now + self._block_seconds

    def _clear_failures_locked(self, scope: str, client_id: str) -> None:
        self._failures.pop((scope, client_id), None)

    def by_key(self, key: str | None) -> Principal:
        if key and key.isascii():
            for expected, user in self._keys:
                if secrets.compare_digest(expected, key):
                    return user
        raise HTTPException(401, "invalid_credentials")

    def has_reviewer_session(self, request: Request) -> bool:
        token = request.cookies.get(COOKIE, "")
        if not token:
            return False
        now = time.monotonic()
        with self._lock:
            session = self._sessions.get(token)
            if not session:
                return False
            if session[0] <= now:
                self._sessions.pop(token, None)
                return False
            return session[1].role == "reviewer"

    def login(self, key: str | None, ticket: str | None, client_id: str = "local") -> str:
        now = time.monotonic()
        with self._lock:
            self._check_limit_locked("session", client_id, now)

        if ticket is not None:
            with self._lock:
                self._check_limit_locked("session", client_id, now)
                expired = self._expires is not None and now > self._expires
                valid = (
                    bool(ticket)
                    and ticket.isascii()
                    and bool(self._ticket)
                    and not expired
                    and secrets.compare_digest(self._ticket, ticket)
                )
                if not valid:
                    self._record_failure_locked("session", client_id, now)
                    raise HTTPException(401, "invalid_ticket")
                self._ticket = None
                self._clear_failures_locked("session", client_id)
                user = Principal("reviewer", self._default)
        else:
            try:
                user = self.by_key(key)
            except HTTPException:
                with self._lock:
                    self._record_failure_locked("session", client_id, now)
                raise
            if user.role != "reviewer":
                with self._lock:
                    self._record_failure_locked("session", client_id, now)
                raise HTTPException(403, "reviewer_required")
            with self._lock:
                self._clear_failures_locked("session", client_id)

        token = secrets.token_urlsafe(32)
        with self._lock:
            self._prune_locked(now)
            self._sessions[token] = (now + SESSION_TTL, user)
        return token

    def logout(self, request: Request) -> None:
        with self._lock:
            self._sessions.pop(request.cookies.get(COOKIE, ""), None)

    def require(self, role: str):
        def check(request: Request, key: str | None = Security(HEADER)) -> Principal:
            client_id = _client_id(request)
            now = time.monotonic()
            if key is not None:
                with self._lock:
                    self._check_limit_locked("api_key", client_id, now)
                try:
                    user = self.by_key(key)
                except HTTPException:
                    with self._lock:
                        self._record_failure_locked("api_key", client_id, now)
                    raise
                with self._lock:
                    self._clear_failures_locked("api_key", client_id)
            elif role == "reviewer":
                token = request.cookies.get(COOKIE, "")
                with self._lock:
                    session = self._sessions.get(token)
                    if session and session[0] <= now:
                        self._sessions.pop(token, None)
                        session = None
                if not session:
                    raise HTTPException(401, "sign_in_required")
                if request.method != "GET" and request.headers.get("X-Review-UI") != "1":
                    raise HTTPException(403, "review_header_required")
                user = session[1]
            else:
                raise HTTPException(401, "key_required")
            if user.role != role:
                raise HTTPException(403, "wrong_role")
            request.state.actor = user.code or user.role
            return user

        return check
