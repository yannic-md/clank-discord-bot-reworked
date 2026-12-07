from datetime import datetime

from core.enums.language import SupportedLanguage


def format_number(language: SupportedLanguage, number: int) -> str:
    """`4000` -> `4.000` (German) / `4,000` (English)."""
    text = f"{number:,}"
    return text.replace(",", ".") if language is SupportedLanguage.GERMAN else text


def format_date(language: SupportedLanguage, moment: datetime) -> str:
    """A day as plain text, where Discord's own timestamps do not work (the description of a dropdown option): `03.12.2026`
    (German) / `2026-12-03` (English)."""
    return moment.strftime("%d.%m.%Y" if language is SupportedLanguage.GERMAN else "%Y-%m-%d")
