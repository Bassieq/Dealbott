from __future__ import annotations

import json
import re
from urllib.parse import quote_plus, urlencode

from bs4 import BeautifulSoup, Tag

from ...engines.base_engine import BaseEngine
from ...models.ad import Ad
from ...models.search import Search
from ...utils.logging import Logger
from .http_client import AsyncHttpClient


class MarktplaatsEngine(BaseEngine):
    _LEGACY_CATEGORY_ALIASES = {
        "fietsen-en-brommers/brommers/scooters": "fietsen-en-brommers/brommeronderdelen-scooters",
    }

    def __init__(self, client: AsyncHttpClient | None = None) -> None:
        self.client = client or AsyncHttpClient()
        self._logger = Logger(name="dealbot.marktplaats").get_logger()
        self.last_search_diagnostic: dict[str, str | int | float] = {}

    async def search(self, search: Search) -> list[Ad]:
        normalized_category = self._normalize_category(search.category)
        max_results = max(1, search.max_results)
        per_page = min(30, max_results)
        max_pages = max(1, (max_results + per_page - 1) // per_page)

        aggregated_results: list[Ad] = []
        zero_reason = "no_results"
        last_url = ""
        had_http_error = False

        for page in range(1, max_pages + 1):
            url = self._build_search_url(
                query=search.query,
                category=normalized_category,
                location=search.location,
                postal_code=search.postal_code,
                radius_km=search.radius_km,
                condition=search.condition,
                limit=per_page,
                page=page,
            )
            last_url = url
            self._logger.info("SEARCH URL")
            self._logger.info("%s", url)
            self._logger.info("QUERY")
            self._logger.info("%s", search.query)

            try:
                html = await self._fetch_page(url)
            except Exception as exc:
                had_http_error = True
                zero_reason = f"http_error: {exc}"
                self._logger.error(
                    "Marktplaats search failed query=%s page=%s error=%s",
                    search.query,
                    page,
                    exc,
                )
                # Fallback to query-only URL when the category path is invalid.
                if normalized_category and page == 1:
                    fallback_url = self._build_search_url(
                        query=search.query,
                        category=None,
                        location=search.location,
                        postal_code=search.postal_code,
                        radius_km=search.radius_km,
                        condition=search.condition,
                        limit=per_page,
                        page=1,
                    )
                    last_url = fallback_url
                    self._logger.warning(
                        "Marktplaats category path fallback query=%s from_category=%s fallback_url=%s",
                        search.query,
                        normalized_category,
                        fallback_url,
                    )
                    try:
                        html = await self._fetch_page(fallback_url)
                    except Exception as fallback_exc:
                        zero_reason = f"http_error_fallback: {fallback_exc}"
                        self._logger.error(
                            "Marktplaats fallback search failed query=%s error=%s",
                            search.query,
                            fallback_exc,
                        )
                        break
                else:
                    break

            html_results = self._parse_results(html)
            next_data_results = self._parse_next_data_results(html)
            chosen_results = self._choose_richer_results(html_results, next_data_results)
            page_results = self._deduplicate_results(chosen_results)
            if next_data_results and chosen_results is next_data_results:
                self._logger.info(
                    "Using __NEXT_DATA__ payload for Marktplaats query=%s page=%s results=%s",
                    search.query,
                    page,
                    len(page_results),
                )

            if not page_results and self._looks_like_blocked_response(html):
                zero_reason = "blocked_or_js_challenge"
                self._logger.error(
                    "Marktplaats response appears blocked or JS-only for query=%s page=%s",
                    search.query,
                    page,
                )
                fallback_results = await self._search_via_category_fallback(search)
                if fallback_results:
                    page_results = self._deduplicate_results(fallback_results)

            if not page_results:
                if zero_reason == "no_results":
                    zero_reason = "no_results_in_response"
                break

            aggregated_results.extend(page_results)
            aggregated_results = self._deduplicate_results(aggregated_results)
            if len(aggregated_results) >= max_results:
                break

        results = aggregated_results[:max_results]
        self.last_search_diagnostic = {
            "query": search.query,
            "url": last_url,
            "category": normalized_category or "",
            "results": len(results),
            "reason": "ok" if results else zero_reason,
            "had_http_error": int(had_http_error),
        }
        if not results:
            self._logger.warning(
                "Marktplaats zero-results query=%s reason=%s url=%s",
                search.query,
                zero_reason,
                last_url,
            )
        self._logger.info(
            "Marktplaats search finished query=%s results=%s",
            search.query,
            len(results),
        )
        return results

    def _normalize_category(self, category: str | None) -> str | None:
        if category is None:
            return None
        cleaned = category.strip().strip("/")
        if not cleaned:
            return None
        if cleaned in self._LEGACY_CATEGORY_ALIASES:
            return self._LEGACY_CATEGORY_ALIASES[cleaned]
        return cleaned

    def _build_search_url(
        self,
        *,
        query: str,
        category: str | None,
        location: str | None,
        postal_code: str | None,
        radius_km: int | None,
        condition: str | None,
        limit: int,
        page: int,
    ) -> str:
        encoded_query = quote_plus(query.strip()) if query.strip() else ""
        if category:
            base_path = f"/l/{category}/"
            if encoded_query:
                base_path = f"{base_path}q/{encoded_query}/"
        elif encoded_query:
            base_path = f"/q/{encoded_query}/"
        else:
            base_path = "/"

        if page > 1:
            base_path = f"{base_path}p/{page}/"

        params = {
            "location": location or "",
            "postcode": postal_code or "",
            "distanceMeters": str(radius_km * 1000) if radius_km is not None else "",
            "condition": condition or "",
            "limit": limit,
        }
        query_string = urlencode({key: value for key, value in params.items() if value})
        url = f"https://www.marktplaats.nl{base_path}"
        if query_string:
            return f"{url}?{query_string}"
        return url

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
                if not self._is_valid_ad_link(href):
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
            if not self._is_valid_ad_link(href):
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

    def _parse_next_data_results(self, html: str) -> list[Ad]:
        soup = BeautifulSoup(html, "html.parser")
        next_data = soup.find("script", id="__NEXT_DATA__")
        if next_data is None:
            return []
        payload_text = next_data.string
        if not payload_text:
            return []

        try:
            payload = json.loads(payload_text)
        except json.JSONDecodeError:
            return []

        listings = (
            payload.get("props", {})
            .get("pageProps", {})
            .get("searchRequestAndResponse", {})
            .get("listings", [])
        )
        if not isinstance(listings, list):
            return []

        ads: list[Ad] = []
        for listing in listings:
            if not isinstance(listing, dict):
                continue
            title_value = listing.get("title")
            vip_url_value = listing.get("vipUrl")
            if not isinstance(title_value, str) or not isinstance(vip_url_value, str):
                continue

            title = title_value.strip()
            if not title:
                continue
            url = (
                vip_url_value
                if vip_url_value.startswith("http")
                else f"https://www.marktplaats.nl{vip_url_value}"
            )

            price = None
            price_info = listing.get("priceInfo")
            if isinstance(price_info, dict):
                price_cents = price_info.get("priceCents")
                if isinstance(price_cents, int):
                    price = float(price_cents) / 100

            description_value = listing.get("description")
            description = (
                description_value.strip()
                if isinstance(description_value, str) and description_value.strip()
                else None
            )

            location = None
            location_info = listing.get("location")
            if isinstance(location_info, dict):
                city_name = location_info.get("cityName")
                if isinstance(city_name, str) and city_name.strip():
                    location = city_name.strip()

            seller = None
            seller_info = listing.get("sellerInformation")
            if isinstance(seller_info, dict):
                seller_name = seller_info.get("sellerName")
                if isinstance(seller_name, str) and seller_name.strip():
                    seller = seller_name.strip()

            image = None
            pictures = listing.get("pictures")
            if isinstance(pictures, list) and pictures:
                first_picture = pictures[0]
                if isinstance(first_picture, dict):
                    image_url = first_picture.get("url")
                    if isinstance(image_url, str) and image_url.strip():
                        image = image_url.strip()

            item_id = listing.get("itemId")
            advertisement_id = (
                item_id.strip()
                if isinstance(item_id, str) and item_id.strip()
                else self._extract_advertisement_id(url)
            )

            ads.append(
                Ad(
                    title=title,
                    url=url,
                    advertisement_id=advertisement_id,
                    price=price,
                    description=description,
                    location=location,
                    image=image,
                    seller=seller,
                )
            )
        return ads

    def _choose_richer_results(self, html_ads: list[Ad], next_data_ads: list[Ad]) -> list[Ad]:
        if not next_data_ads:
            return html_ads
        if not html_ads:
            return next_data_ads

        def _richness_score(items: list[Ad]) -> int:
            return sum(
                (1 if ad.price is not None else 0)
                + (1 if bool(ad.seller) else 0)
                + (1 if bool(ad.description) else 0)
                + (1 if bool(ad.image) else 0)
                for ad in items
            )

        return next_data_ads if _richness_score(next_data_ads) > _richness_score(html_ads) else html_ads

    def _is_valid_ad_link(self, href: str) -> bool:
        if not href:
            return False
        cleaned = href.strip().lower()
        if cleaned.startswith("#"):
            return False
        if cleaned.startswith("javascript:"):
            return False
        return "/v/" in cleaned or "/item/" in cleaned

    def _looks_like_blocked_response(self, html: str) -> bool:
        lowered = html.lower()
        # Marktplaats currently serves a shell + AWS WAF challenge script to some
        # non-browser clients; in that mode ad result links are absent.
        if "challenge.compact.js" in lowered or "edge.sdk.awswaf.com" in lowered:
            return True
        return "ga naar advertenties" in lowered and "/v/" not in lowered

    async def _search_via_category_fallback(self, search: Search) -> list[Ad]:
        category = (search.category or "").strip().strip("/")
        if not category:
            return []

        fallback_url = f"https://www.marktplaats.nl/l/{category}/"
        self._logger.warning(
            "Marktplaats fallback activated for query=%s category=%s url=%s",
            search.query,
            category,
            fallback_url,
        )
        try:
            html = await self._fetch_page(fallback_url)
        except Exception as exc:
            self._logger.error(
                "Marktplaats fallback failed query=%s category=%s error=%s",
                search.query,
                category,
                exc,
            )
            return []

        candidates = self._parse_results(html)
        if not candidates:
            return []

        query_tokens = [token for token in search.query.lower().split() if token]
        if not query_tokens:
            return candidates

        filtered: list[Ad] = []
        for ad in candidates:
            haystack = f"{ad.title or ''} {ad.description or ''}".lower()
            if all(token in haystack for token in query_tokens):
                filtered.append(ad)
        return filtered

    def _extract_advertisement_id(self, url: str) -> str | None:
        patterns = [
            r"/v/[^/]+/([a-z]\d+)",
            r"/v/[^/]+/(\d+)",
            r"/([a-z]\d+)(?:[-/?]|$)",
            r"/(\d+)(?:[-/?]|$)",
            r"[?&]adId=([a-z0-9]+)",
        ]
        for pattern in patterns:
            match = re.search(pattern, url)
            if match is not None:
                return match.group(1)
        return None

    def _deduplicate_results(self, ads: list[Ad]) -> list[Ad]:
        seen: set[str] = set()
        unique: list[Ad] = []
        for ad in ads:
            key = ad.advertisement_id or ad.url
            if key in seen:
                continue
            seen.add(key)
            unique.append(ad)
        return unique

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
