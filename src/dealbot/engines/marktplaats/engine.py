from __future__ import annotations

import re
from urllib.parse import urlencode

from bs4 import BeautifulSoup, Tag

from ...engines.base_engine import BaseEngine
from ...models.ad import Ad
from ...models.search import Search
from ...utils.logging import Logger
from .http_client import AsyncHttpClient


class MarktplaatsEngine(BaseEngine):
    def __init__(self, client: AsyncHttpClient | None = None) -> None:
        self.client = client or AsyncHttpClient()
        self._logger = Logger(name="dealbot.marktplaats").get_logger()

    async def search(self, search: Search) -> list[Ad]:
        params = {
            "q": search.query,
            "location": search.location or "",
            "postcode": search.postal_code or "",
            "distanceMeters": (
                str(search.radius_km * 1000) if search.radius_km is not None else ""
            ),
            "categoryId": search.category or "",
            "condition": search.condition or "",
            "limit": search.max_results,
        }
        query_string = urlencode({key: value for key, value in params.items() if value})
        url = (
            f"https://www.marktplaats.nl/?{query_string}"
            if query_string
            else "https://www.marktplaats.nl/"
        )
        self._logger.info(
            "Marktplaats search started query=%s url=%s", search.query, url
        )
        try:
            html = await self._fetch_page(url)
        except Exception as exc:
            self._logger.error(
                "Marktplaats search failed query=%s error=%s", search.query, exc
            )
            return []
        results = self._parse_results(html)[: search.max_results]
        self._logger.info(
            "Marktplaats search finished query=%s results=%s",
            search.query,
            len(results),
        )
        return results

    async def run(self) -> None:
        return None

    async def _fetch_page(self, url: str) -> str:
        base_url = getattr(self.client, "base_url", "https://www.marktplaats.nl")
        robots_url = f"{base_url}/robots.txt"
        try:
            await self.client.get_text(robots_url)
        except Exception:
            pass
        return await self.client.get_text(url)

    def _parse_results(self, html: str) -> list[Ad]:
        soup = BeautifulSoup(html, "html.parser")
        ads: list[Ad] = []
        article_candidates = soup.select("article")
        if article_candidates:
            for container in article_candidates:
                link = container.select_one("a[href]")
                if link is None:
                    continue
                title = (link.get_text(" ", strip=True) or "").strip()
                href = link.get("href")
                if not title or not isinstance(href, str):
                    continue
                url = (
                    href
                    if href.startswith("http")
                    else f"https://www.marktplaats.nl{href}"
                )
                price = self._extract_price(container)
                location = self._extract_text(
                    container, ["location", "plaats", "gebied"]
                )
                seller = self._extract_text(
                    container, ["verkoper", "seller", "verkoper:"]
                )
                posting_date = self._extract_text(
                    container, ["geplaatst", "plaatsing", "posted", "vandaag"]
                )
                image = self._extract_image(container)
                ads.append(
                    Ad(
                        title=title,
                        url=url,
                        advertisement_id=self._extract_advertisement_id(url),
                        price=price,
                        location=location,
                        image=image,
                        seller=seller,
                        posting_date=posting_date,
                    )
                )
            if ads:
                return ads

        # Fallback: collect any direct links that look like advertisements.
        for link in soup.select("a[href]"):
            title = (link.get_text(" ", strip=True) or "").strip()
            href = link.get("href")
            if not title or not isinstance(href, str):
                continue
            if not href.startswith("http"):
                href = f"https://www.marktplaats.nl{href}"
            ads.append(
                Ad(
                    title=title,
                    url=href,
                    advertisement_id=self._extract_advertisement_id(href),
                )
            )
        return ads

    def _extract_advertisement_id(self, url: str) -> str | None:
        patterns = [
            r"/v/[^/]+/(\d+)",
            r"/(\d+)(?:\?|$)",
            r"[?&]adId=(\d+)",
        ]
        for pattern in patterns:
            match = re.search(pattern, url)
            if match is not None:
                return match.group(1)
        return None

    def _extract_price(self, article: Tag | BeautifulSoup) -> float | None:
        for candidate in article.find_all(string=True):
            text = str(candidate).strip()
            if not text:
                continue
            if re.search(r"\d+", text) and "€" in text:
                numbers = re.findall(r"\d+", text.replace(".", ""))
                if numbers:
                    return float(numbers[0])
        return None

    def _extract_image(self, article: Tag | BeautifulSoup) -> str | None:
        image = article.select_one("img[src]")
        if image is None:
            return None
        src = image.get("src")
        if not src:
            return None
        src_text = str(src)
        return (
            src_text
            if src_text.startswith("http")
            else f"https://www.marktplaats.nl{src_text}"
        )

    def _extract_text(
        self, article: Tag | BeautifulSoup, keywords: list[str]
    ) -> str | None:
        for element in article.find_all(string=True):
            text = str(element).strip()
            if not text:
                continue
            lowered = text.lower()
            if any(keyword.lower() in lowered for keyword in keywords):
                return text
        return None

    async def close(self) -> None:
        await self.client.close()
