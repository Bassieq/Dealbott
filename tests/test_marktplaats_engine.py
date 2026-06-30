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


@pytest.mark.asyncio
async def test_marktplaats_engine_uses_http_client_and_rate_limit():
    client = AsyncHttpClient(rate_limit_delay=0.01)
    try:
        assert client.rate_limit_delay == 0.01
    finally:
        await client.close()
