import asyncio
from dealbot.app import DealBotApp


async def main() -> None:
    app = DealBotApp()
    result = await app.test_once()
    ads = result.get("ads")
    duplicates = result.get("duplicates")
    filtered = result.get("filtered")

    unique = "n/a"
    after_filters = "n/a"
    if isinstance(ads, int) and isinstance(duplicates, int):
        unique = ads - duplicates
    if isinstance(ads, int) and isinstance(filtered, int):
        after_filters = ads - filtered

    print("TOTALS_FROM_RUNTIME")
    print("Total ads fetched:", ads)
    print("Duplicates removed:", duplicates)
    print("Unique ads:", unique)
    print("Ads after profile filters:", after_filters)
    print("Telegram notifications:", result.get("notified"))


if __name__ == "__main__":
    asyncio.run(main())
