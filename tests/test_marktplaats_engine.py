import json

import pytest

from dealbot.engines.marktplaats.engine import MarktplaatsEngine
from dealbot.engines.marktplaats.http_client import AsyncHttpClient
from dealbot.models.search import Search


class StubClient:
    def __init__(self, html: str, robots: str = "User-agent: *\nDisallow: \n") -> None:
        self.html = html
        self.robots = robots
        self.calls: list[str] = []

    async def get_text(self, url: str) -> str:
        self.calls.append(url)
        if url.endswith("/robots.txt"):
            return self.robots
        return self.html

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_marktplaats_engine_parses_ads_from_html():
    html = """
    <html><body>
      <a href="/item/1">iPhone 14</a>
      <a href="https://example.com/item/2">Galaxy S24</a>
    </body></html>
    """
    client = StubClient(html)
    engine = MarktplaatsEngine(client=client)

    results = await engine.search(Search(query="iphone"))

    assert len(results) == 2
    assert results[0].title == "iPhone 14"
    assert results[0].url == "https://www.marktplaats.nl/item/1"
    assert any("/q/iphone/" in call for call in client.calls)


@pytest.mark.asyncio
async def test_marktplaats_engine_ignores_navigation_links_and_keeps_ads():
        html = """
        <html><body>
            <article>
                <a href="#main-container">Ga naar advertenties</a>
            </article>
            <article>
                <a href="/v/telecommunicatie/m2234567890-iphone-14-pro">iPhone 14 Pro</a>
            </article>
        </body></html>
        """
        client = StubClient(html)
        engine = MarktplaatsEngine(client=client)

        results = await engine.search(Search(query="iphone"))

        assert len(results) == 1
        assert results[0].title == "iPhone 14 Pro"
        assert results[0].url.endswith("/v/telecommunicatie/m2234567890-iphone-14-pro")


@pytest.mark.asyncio
async def test_marktplaats_engine_parses_ads_from_next_data_shell():
    payload = {
        "props": {
            "pageProps": {
                "searchRequestAndResponse": {
                    "listings": [
                        {
                            "itemId": "m2415803842",
                            "title": "iPhone 16 Pro 256GB",
                            "description": "Zo goed als nieuw",
                            "vipUrl": "/v/telecommunicatie/mobiele-telefoons-apple-iphone/m2415803842-iphone-16-pro-256gb",
                            "priceInfo": {"priceCents": 82000},
                            "location": {"cityName": "Amsterdam"},
                            "sellerInformation": {"sellerName": "Hugo Alves"},
                            "pictures": [
                                {"url": "https://cdn.example.com/ad.jpg"}
                            ],
                        }
                    ]
                }
            }
        }
    }
    html = f"""
    <html>
      <head>
        <script src="https://4422a912521b.edge.sdk.awswaf.com/4422a912521b/b585abc30bbe/challenge.compact.js"></script>
      </head>
      <body>
        <script id="__NEXT_DATA__" type="application/json">{json.dumps(payload)}</script>
      </body>
    </html>
    """
    client = StubClient(html)
    engine = MarktplaatsEngine(client=client)

    results = await engine.search(Search(query="iphone", max_results=5))

    assert len(results) == 1
    assert results[0].title == "iPhone 16 Pro 256GB"
    assert results[0].url.endswith("/v/telecommunicatie/mobiele-telefoons-apple-iphone/m2415803842-iphone-16-pro-256gb")
    assert results[0].advertisement_id == "m2415803842"
    assert results[0].price == 820.0
    assert results[0].location == "Amsterdam"
    assert results[0].seller == "Hugo Alves"
    assert results[0].image == "https://cdn.example.com/ad.jpg"


def test_marktplaats_engine_detects_blocked_shell_response():
        engine = MarktplaatsEngine(client=StubClient(""))
        html = """
        <html>
            <head>
                <script src="https://4422a912521b.edge.sdk.awswaf.com/4422a912521b/b585abc30bbe/challenge.compact.js"></script>
            </head>
            <body>Ga naar advertenties</body>
        </html>
        """

        assert engine._looks_like_blocked_response(html) is True


@pytest.mark.asyncio
async def test_marktplaats_engine_uses_http_client_and_rate_limit():
    client = AsyncHttpClient(rate_limit_delay=0.01)
    try:
        assert client.rate_limit_delay == 0.01
        headers = {key.lower(): value for key, value in client._client.headers.items()}
        assert "mozilla" in headers["user-agent"].lower()
        assert "text/html" in headers["accept"].lower()
        assert "accept-language" in headers
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_marktplaats_engine_uses_category_fallback_when_primary_is_blocked():
    blocked_html = """
    <html>
      <head>
        <script src="https://4422a912521b.edge.sdk.awswaf.com/4422a912521b/b585abc30bbe/challenge.compact.js"></script>
      </head>
      <body>Ga naar advertenties</body>
    </html>
    """
    fallback_html = """
    <html><body>
      <article><a href="/v/auto-s/m111-bmw-320i">BMW 320i</a></article>
      <article><a href="/v/auto-s/m222-audi-a4">Audi A4</a></article>
    </body></html>
    """

    class SequencedClient:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def get_text(self, url: str) -> str:
            self.calls.append(url)
            if url.endswith("/robots.txt"):
                return "User-agent: *\nDisallow: \n"
            if "/l/auto-s/q/" in url:
                return blocked_html
            if "/l/auto-s/" in url:
                return fallback_html
            return blocked_html

        async def close(self) -> None:
            return None

    client = SequencedClient()
    engine = MarktplaatsEngine(client=client)

    results = await engine.search(Search(query="bmw", category="auto-s", max_results=5))

    assert len(results) == 1
    assert results[0].title == "BMW 320i"
    assert any("/l/auto-s/" in call for call in client.calls)


def test_marktplaats_engine_maps_legacy_scooter_category_path() -> None:
    engine = MarktplaatsEngine(client=StubClient("<html></html>"))

    normalized = engine._normalize_category("fietsen-en-brommers/brommers/scooters")

    assert normalized == "fietsen-en-brommers/brommeronderdelen-scooters"


def test_marktplaats_engine_builds_query_urls_with_plus_encoding_and_pagination() -> None:
    engine = MarktplaatsEngine(client=StubClient("<html></html>"))

    url_page_1 = engine._build_search_url(
        query="zip sp",
        category="fietsen-en-brommers/brommeronderdelen-scooters",
        location=None,
        postal_code=None,
        radius_km=None,
        condition=None,
        limit=30,
        page=1,
    )
    url_page_2 = engine._build_search_url(
        query="zip + stage6",
        category=None,
        location=None,
        postal_code=None,
        radius_km=None,
        condition=None,
        limit=30,
        page=2,
    )

    assert "/q/zip+sp/" in url_page_1
    assert "/l/fietsen-en-brommers/brommeronderdelen-scooters/" in url_page_1
    assert "/q/zip+%2B+stage6/p/2/" in url_page_2
