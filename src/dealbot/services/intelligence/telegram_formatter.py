from __future__ import annotations

from pathlib import Path

from ...models.ad import Ad
from .loaders import load_json, dedupe_preserve_order
from .models import InformationFilterResult


class TelegramFormatter:
    def __init__(self, *, data_dir: Path) -> None:
        self._rules = load_json(data_dir / "summary_rules.json")

    def format(self, ad: Ad, result: InformationFilterResult) -> str:
        location = self._resolve_location(ad)
        price = self._format_price(ad.price)
        posted = self._format_posting_date(ad.posting_date)

        lines: list[str] = [
            f"🛵 Scooter {ad.title}",
            f"💰 Prijs {price}",
            f"📍 Locatie {location}",
            f"🕒 Geplaatst {posted}",
            "────────────",
            "🔩 Onderdelen",
        ]

        if result.parts.parts:
            for part in result.parts.parts:
                lines.append(f"- {part.name} [{part.priority}]")
        else:
            lines.append("- Geen herkende onderdelen")

        lines.extend(["────────────", "🔧 Onderhoud"])
        if result.maintenance.maintenance:
            for item in result.maintenance.maintenance:
                lines.append(f"- {item}")
        else:
            lines.append("- Geen onderhoud genoemd")

        lines.extend(["────────────", "⚠️ Problemen"])
        if result.problems.problems:
            for item in result.problems.problems:
                lines.append(f"- {item}")
        else:
            lines.append("- Geen problemen genoemd")

        lines.extend(["────────────", "🧩 Ontbrekende info"])
        if result.missing_information.missing_information:
            for item in result.missing_information.missing_information:
                lines.append(f"- {item}")
        else:
            lines.append("- Geen belangrijke ontbrekende informatie herkend")

        lines.extend(["────────────", "📝 Samenvatting"])
        for item in result.summary.lines:
            lines.append(f"- {item}")

        lines.extend(["", f"🔗 {ad.url}"])
        return "\n".join(lines)

    def _resolve_location(self, ad: Ad) -> str:
        location = (ad.location or "").strip()
        return location if location else "Onbekend"

    def _format_posting_date(self, posting_date: str | None) -> str:
        if not posting_date or not posting_date.strip():
            return "Onbekend"
        return posting_date.strip()

    def _format_price(self, price: float | None) -> str:
        if price is None:
            return "Onbekend"
        value = f"{price:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
        if value.endswith(",00"):
            value = value[:-3]
        return f"€{value}"