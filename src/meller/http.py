"""One polite, sequential HTTP client. The first refusal ends the work: it is never retried."""

import gzip
import json
import time
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass, field
from http import HTTPStatus
from http.client import HTTPException
from importlib.metadata import version

# Says the traffic is automated without naming the owner or this repo.
USER_AGENT = f"catalog-reader/{version('meller-cli')} (automated, read-only)"
TIMEOUT_SECONDS = 90
DELAY_SECONDS = 1.0

_SHOPIFY_SECURITY_REJECTION = 430
_REFUSALS = frozenset(
    {HTTPStatus.FORBIDDEN, HTTPStatus.TOO_MANY_REQUESTS, _SHOPIFY_SECURITY_REJECTION}
)
_MAX_RETRIES = 2
_MAX_RETRY_AFTER_SECONDS = 5


class SourceError(Exception):
    """The store could not be read: network failure, HTTP error or an unexpected answer."""


class RefusedError(SourceError):
    """The store refused the request. Asking again would make it worse."""


@dataclass(slots=True)
class Client:
    """Sends one request at a time, at least `delay` seconds after the previous one ended."""

    delay: float = DELAY_SECONDS
    requests_sent: int = field(default=0, init=False)
    _last_request_at: float | None = field(default=None, init=False)

    def get(self, url: str) -> bytes:
        return self._send(url, None, {"Accept": "application/xml, text/xml"})

    def post_json(self, url: str, body: dict[str, object]) -> bytes:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",  # what the MCP transport asks for
        }
        return self._send(url, json.dumps(body).encode(), headers)

    def _send(self, url: str, data: bytes | None, headers: dict[str, str]) -> bytes:
        headers |= {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}
        retries = 0
        while True:
            self._pace()
            try:
                return self._read(urllib.request.Request(url, data=data, headers=headers))
            except urllib.error.HTTPError as error:
                if error.code in _REFUSALS:
                    raise RefusedError(f"HTTP {error.code} for {url}") from error
                wait = _short_outage_seconds(error)
                if wait is None or retries == _MAX_RETRIES:
                    raise SourceError(f"HTTP {error.code} for {url}") from error
                retries += 1
                time.sleep(wait)
            except (OSError, HTTPException, EOFError, zlib.error) as error:
                raise SourceError(f"{type(error).__name__} for {url}: {error}") from error

    def _pace(self) -> None:
        if self._last_request_at is None:
            return
        wait = self.delay - (time.monotonic() - self._last_request_at)
        if wait > 0:
            time.sleep(wait)

    def _read(self, request: urllib.request.Request) -> bytes:
        self.requests_sent += 1
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                body = response.read()
                compressed = response.headers.get("Content-Encoding", "").lower() == "gzip"
                return gzip.decompress(body) if compressed else body
        finally:
            self._last_request_at = time.monotonic()


def _short_outage_seconds(error: urllib.error.HTTPError) -> int | None:
    """How long to wait before a retry, or None when the answer does not allow one."""
    retry_after = error.headers.get("Retry-After") or ""
    if error.code != HTTPStatus.SERVICE_UNAVAILABLE or not retry_after.isdecimal():
        return None
    seconds = int(retry_after)
    return seconds if seconds <= _MAX_RETRY_AFTER_SECONDS else None
