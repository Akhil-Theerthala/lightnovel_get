from __future__ import annotations

import time
from collections.abc import Callable

import requests

from lightnovel_get import __version__


class FetchError(Exception):
    def __init__(self, url: str, reason: str) -> None:
        super().__init__(f"{url}: {reason}")
        self.url = url
        self.reason = reason


class BotCheckError(FetchError):
    pass


class NotFoundError(FetchError):
    pass


class Fetcher:
    def __init__(
        self,
        delay: float = 0.5,
        timeout: float = 30.0,
        retries: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._delay = delay
        self._timeout = timeout
        self._retries = retries
        self._sleep = sleep
        self._session = requests.Session()
        self._session.headers["User-Agent"] = f"lightnovel-get/{__version__}"
        self._used = False

    def text(self, url: str) -> str:
        response = self._get(url)
        # Without a charset, requests decodes text as ISO-8859-1, which damages UTF-8 pages.
        if "charset" not in response.headers.get("Content-Type", "").lower():
            response.encoding = "utf-8"
        return response.text

    def content(self, url: str) -> bytes:
        return self._get(url).content

    def _get(self, url: str) -> requests.Response:
        attempts = self._retries + 1
        failure = ""
        for attempt in range(attempts):
            self._pause(attempt)
            try:
                response = self._session.get(url, timeout=self._timeout)
            except (
                requests.Timeout,
                requests.ConnectionError,
                requests.exceptions.ChunkedEncodingError,
            ) as error:
                failure = _describe(error)
                continue
            except requests.RequestException as error:
                raise FetchError(url, str(error)) from error
            if response.headers.get("cf-mitigated", "").lower() == "challenge":
                raise BotCheckError(url, "the host returned a Cloudflare bot check")
            status = response.status_code
            if status == 404:
                raise NotFoundError(url, "HTTP 404, the page does not exist")
            if status == 429 or status >= 500:
                failure = f"HTTP {status}"
                continue
            if status >= 400:
                raise FetchError(url, f"HTTP {status}")
            return response
        raise FetchError(url, f"{failure} (after {attempts} attempts)")

    def _pause(self, attempt: int) -> None:
        if attempt:
            self._sleep(max(self._delay, 2.0 ** (attempt - 1)))
        elif self._used:
            self._sleep(self._delay)
        self._used = True


def _describe(error: requests.RequestException) -> str:
    if isinstance(error, requests.Timeout):
        return "the request timed out"
    return "the connection failed"
