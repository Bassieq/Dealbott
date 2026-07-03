import asyncio
from dealbot.core.config import Config
from dealbot.storage.database import DatabaseManager
from dealbot.profiles.manager import ProfileManager
from dealbot.engines.marktplaats.engine import MarktplaatsEngine
from dealbot.models.search import Search


async def main() -> None:
    Config._instance = None
    settings = Config(database_path="/workspaces/Dealbott/live_piaggio_validation.db")
    manager = ProfileManager(DatabaseManager(settings.database_path))
    profile = manager.get("Piaggio Zip SP")
    if profile is None:
        raise SystemExit("Piaggio Zip SP profile not found")

    engine = MarktplaatsEngine()
    queries = profile.effective_queries()

    print("PROFILE", profile.name)
    print("CATEGORY", profile.category)
    print("QUERIES", len(queries))

    total_ads_fetched = 0
    unique_ads: dict[str, str] = {}
    zero_queries = 0
    zero_queries_404 = 0

    for query in queries:
        ads = await engine.search(
            Search(query=query, category=profile.category, max_results=30)
        )
        diagnostic = dict(engine.last_search_diagnostic)
        print(f"{query} -> {len(ads)} ads")
        if not ads:
            zero_queries += 1
            reason = str(diagnostic.get("reason", "unknown"))
            print(f"reason: {reason}")
            if "404" in reason:
                zero_queries_404 += 1

        for ad in ads:
            key = (ad.advertisement_id or ad.url or "").strip().lower()
            if key:
                unique_ads[key] = ad.url
        total_ads_fetched += len(ads)

    print("TOTAL_ADS_FETCHED", total_ads_fetched)
    print("DUPLICATES_REMOVED", max(0, total_ads_fetched - len(unique_ads)))
    print("UNIQUE_ADS", len(unique_ads))
    print("ZERO_QUERIES", zero_queries)
    print("ZERO_QUERIES_WITH_404", zero_queries_404)

    await engine.close()


if __name__ == "__main__":
    asyncio.run(main())
