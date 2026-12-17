import atexit
import logging
import os
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from functools import cache
from math import ceil

import httpx2

from .contract import (
    PermanentProviderError,
    ProviderNotImplementedError,
    SearchRequest,
    SearchResult,
    TemporaryProviderError,
)
from .yandex_html import SPAN, parse_search_page

SEARCH_URL = "https://yandex.by/maps/"
MAX_DOCUMENT_BYTES = 8 * 1024 * 1024


@cache
def _worker_client() -> httpx2.Client:
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    client = httpx2.Client(
        timeout=httpx2.Timeout(5.0, connect=2.0),
        follow_redirects=False,
        trust_env=False,
    )
    atexit.register(client.close)
    return client


def _retry_after(response: httpx2.Response) -> int:
    value = response.headers.get("Retry-After", "").strip()
    fallback = 60 if response.status_code == 429 else 0
    if not value:
        return fallback
    try:
        if value.isascii() and value.isdecimal():
            seconds = int(value)
        else:
            seconds = ceil(
                (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
            )
    except ValueError, TypeError, OverflowError:
        return fallback
    return min(max(0, seconds), 86400)


def _read_document(response: httpx2.Response) -> bytes:
    status = response.status_code
    if status in (408, 429) or 500 <= status < 600:
        raise TemporaryProviderError(
            "Yandex Maps unavailable", retry_after=_retry_after(response)
        )
    if status != 200:
        raise PermanentProviderError("PROVIDER_REQUEST_REJECTED")
    if (
        response.headers.get("content-type", "").split(";")[0].strip().lower()
        != "text/html"
    ):
        raise PermanentProviderError("PROVIDER_INVALID_RESPONSE")

    document = bytearray()
    for chunk in response.iter_bytes(chunk_size=65536):
        if len(document) + len(chunk) > MAX_DOCUMENT_BYTES:
            raise PermanentProviderError("PROVIDER_INVALID_RESPONSE")
        document.extend(chunk)
    return bytes(document)


class YandexMapsProvider:
    def search(self, request: SearchRequest) -> SearchResult:
        if os.getenv("TRACKER_YANDEX_MAPS_ENABLED") != "1":
            raise ProviderNotImplementedError("yandex_maps")
        if not (
            request.target_place_id.isascii() and request.target_place_id.isdecimal()
        ):
            raise PermanentProviderError("PROVIDER_INVALID_PLACE_ID")
        params = {
            "ll": f"{request.longitude},{request.latitude}",
            "spn": f"{SPAN[0]},{SPAN[1]}",
            "text": request.keyword,
        }
        try:
            with _worker_client().stream("GET", SEARCH_URL, params=params) as response:
                document = _read_document(response)
        except httpx2.HTTPError:
            raise TemporaryProviderError("Yandex Maps transport error") from None
        return parse_search_page(document, request)
