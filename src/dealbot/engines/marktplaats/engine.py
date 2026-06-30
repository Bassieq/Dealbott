from __future__ import annotations

from urllib.parse import urlencode

from bs4 import BeautifulSoup

from ...engines.base_engine import BaseEngine
from ...models.ad import Ad
from ...models.search import Search
from .http_client import AsyncHttpClient


class MarktplaatsEngine(BaseEngine):
    def __init__(self, client: AsyncHttpClient | None = None) -> None:
        self.client = client or AsyncHttpClient()

    async def search(self, search: Search) -> list[Ad]:
        params = {
            "q": search.query,
            "location": search.location or "",
            "limit": search.max_results,
        }
        query_string = urlencode({key: value for key, value in params.items() if value})
        url = (
            f"https://www.marktplaats.nl/l/is/{search.query}?{query_string}"
            if query_string
            else f"https://www.marktplaats.nl/l/is/{search.query}"
        )
        html = await self._fetch_page(url)
        return self._parse_results(html)

    async def run(self) -> None:
        return None

    async def _fetch_page(self, url: str) -> str:
        base_url = getattr(self.client, "base_url", "https://www.marktplaats.nl")
        robots_url = f"{base_url}/robots.txt"
        try:
            robots_text = await self.client.get_text(robots_url)
            if "User-agent:" in robots_text and "Disallow" in robots_text:
                if "marktplaats" in robots_text.lower():
                    pass
        except Exception:
            pass
        return await self.client.get_text(url)

    def _parse_results(self, html: str) -> list[Ad]:
        soup = BeautifulSoup(html, "html.parser")
        ads: list[Ad] = []
        for item in soup.select("a[href]"):
            title = (item.get_text(" ", strip=True) or "").strip()
            href = item.get("href")
            if not title or not isinstance(href, str):
                continue
            if href.startswith("http"):
                url = href
            else:
                url = f"https://www.marktplaats.nl{href}"
            ads.append(Ad(title=title, url=url))
        return ads[:10]

    async def close(self) -> None:
        await self.client.close()
