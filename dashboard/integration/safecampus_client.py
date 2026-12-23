"""Standard-library HTTP adapter for the Policy Agent and video reader.

Use the relevant function from the producing component. Importing this module
does not open a connection or read/send records. No key is packaged here.
"""

import json
import threading
import time
from collections.abc import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

RETRYABLE_HTTP_CODES = {429, 502, 503, 504}
DEFAULT_DEADLINE_SECONDS = 12.0
DEFAULT_HEARTBEAT_DEADLINE_SECONDS = 3.0
REQUEST_TIMEOUT_SECONDS = 5.0
BASE_BACKOFF_SECONDS = 0.4

_HB_LOCK = threading.Lock()
_HB_SEQ: dict[tuple[str, str], int] = {}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _validate_base_url(base_url: str) -> str:
    url = urlsplit(base_url)
    local = url.hostname in {"localhost", "127.0.0.1", "::1"}
    if not url.hostname or not (url.scheme == "https" or (local and url.scheme == "http")):
        raise ValueError("Use HTTPS outside the local machine.")
    if url.query or url.fragment or url.username or url.password:
        raise ValueError("Pass only the server base URL.")
    return base_url.rstrip("/")


def _retry_delay(attempt: int, exc: Exception | None, remaining: float) -> float:
    delay = min(BASE_BACKOFF_SECONDS * (2**attempt), 4.0)
    if isinstance(exc, HTTPError) and exc.headers:
        raw = exc.headers.get("Retry-After")
        if raw:
            try:
                delay = max(delay, min(float(raw), 5.0))
            except ValueError:
                pass
    return max(0.0, min(delay, remaining))


def _post_with_retry(
    base_url: str,
    key: str,
    path: str,
    body: dict,
    *,
    deadline_seconds: float,
    should_abort: Callable[[], bool] | None = None,
) -> dict:
    clean_base = _validate_base_url(base_url)
    payload_bytes = json.dumps(body, allow_nan=False).encode("utf-8")
    deadline = time.monotonic() + deadline_seconds
    opener = build_opener(NoRedirect())
    attempt = 0

    while True:
        if should_abort and should_abort():
            raise RuntimeError("Superseded by a newer camera heartbeat state.")
        remaining = deadline - time.monotonic()
        if remaining <= 0 and attempt > 0:
            raise TimeoutError("SafeCampus request deadline exceeded.")
        timeout = min(REQUEST_TIMEOUT_SECONDS, max(0.2, remaining))
        request = Request(
            clean_base + path,
            data=payload_bytes,
            method="POST",
            headers={"X-API-Key": key, "Content-Type": "application/json"},
        )
        try:
            with opener.open(request, timeout=timeout) as response:
                return json.load(response)
        except HTTPError as exc:
            if exc.code not in RETRYABLE_HTTP_CODES:
                # Re-raise with a clean reason without leaking credentials or request payloads.
                raise HTTPError(
                    clean_base + path, exc.code, f"HTTP {exc.code} from SafeCampus API", exc.headers, None
                ) from None
            last_exc: Exception = exc
        except (URLError, TimeoutError, OSError) as exc:
            last_exc = exc

        remaining = deadline - time.monotonic()
        if remaining <= 0.05 or attempt >= 3:
            raise last_exc
        if should_abort and should_abort():
            raise RuntimeError("Superseded by a newer camera heartbeat state.")
        delay = _retry_delay(attempt, last_exc, remaining)
        if delay <= 0:
            raise last_exc
        time.sleep(delay)
        attempt += 1


def send_alert(base_url: str, policy_key: str, policy_output: dict) -> dict:
    """Use the same immutable, JSON-serializable payload on delivery retries."""
    return _post_with_retry(
        base_url,
        policy_key,
        "/api/v1/alerts",
        policy_output,
        deadline_seconds=DEFAULT_DEADLINE_SECONDS,
    )


def send_heartbeat(base_url: str, stream_key: str, camera_id: str, is_online: bool) -> dict:
    """Pass the current state measured by the video reader without replaying stale states."""
    if not isinstance(is_online, bool):
        raise TypeError("is_online must be a boolean")
    scope = (_validate_base_url(base_url), camera_id)
    with _HB_LOCK:
        seq = _HB_SEQ.get(scope, 0) + 1
        _HB_SEQ[scope] = seq

    def superseded() -> bool:
        with _HB_LOCK:
            return _HB_SEQ.get(scope, 0) != seq

    return _post_with_retry(
        base_url,
        stream_key,
        "/api/v1/cameras/heartbeat",
        {"camera_id": camera_id, "state": "online" if is_online else "offline"},
        deadline_seconds=DEFAULT_HEARTBEAT_DEADLINE_SECONDS,
        should_abort=superseded,
    )
