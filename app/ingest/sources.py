"""Reading export pages from the Corvana API, politely."""

import asyncio
import random
import time
from urllib.parse import parse_qs, urlsplit

import httpx
from pydantic import ValidationError

from app.ingest.pipeline import ExportPage

MAX_ATTEMPTS = 5
MAX_WAIT_SECONDS = 60


class SourceError(Exception):
    """The pull can't go on. Carries a code only."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class HttpPageSource:
    def __init__(self, client: httpx.AsyncClient, base_url: str, token: str, rps: float, retry_base: float):
        self.client, self.url = client, base_url.rstrip("/") + "/members"
        # "Bearer " with nothing after it is an illegal header, and the mock needs no token.
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.gap, self.retry_base = 1 / rps, retry_base
        self.next_start = 0.0

    async def fetch(self, number: int) -> ExportPage:
        for attempt in range(MAX_ATTEMPTS):
            await self._pace()
            wait = self.retry_base * 2**attempt * random.uniform(1, 1.5)
            try:
                response = await self.client.get(self.url, params={"page": number}, headers=self.headers)
            except httpx.TransportError:
                code = "source_unreachable"
            else:
                if response.status_code == 200:
                    return self._parse(response, number)
                code = f"source_http_{response.status_code}"
                if response.status_code == 429:
                    wait = _retry_after(response) or wait
                elif response.status_code < 500:
                    break  # 401, 404...: asking again won't help
            if attempt < MAX_ATTEMPTS - 1:
                await asyncio.sleep(min(wait, MAX_WAIT_SECONDS))
        raise SourceError(code)

    async def _pace(self) -> None:
        """Keep a minimum gap between requests, retries included."""
        now = time.monotonic()
        start = max(now, self.next_start)
        self.next_start = start + self.gap
        await asyncio.sleep(start - now)

    def _parse(self, response: httpx.Response, number: int) -> ExportPage:
        try:
            page = ExportPage.model_validate(response.json())
        except (ValueError, ValidationError):
            raise SourceError("source_invalid_page") from None  # the original error holds member data
        if page.page != number:
            raise SourceError("source_wrong_page")
        return page


def next_page_number(page: ExportPage) -> int | None:
    if page.next_page is None:
        return None
    value = parse_qs(urlsplit(page.next_page).query).get("page", [""])[0]
    if not value.isdecimal() or int(value) <= page.page:  # would loop forever
        raise SourceError("source_bad_pagination")
    return int(value)


def _retry_after(response: httpx.Response) -> float | None:
    try:
        return max(0.0, float(response.headers.get("Retry-After", "")))
    except ValueError:
        return None
