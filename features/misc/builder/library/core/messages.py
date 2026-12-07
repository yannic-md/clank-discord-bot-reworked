from core.discord_api.limits import MAX_FOLDERS_PER_OWNER, MAX_IMPORT_BYTES
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.misc.builder.library.core.models import LibraryError

_DOMAIN: str = "builder.library"
IMPORT_SIZE_TEXT: str = f"{MAX_IMPORT_BYTES // 1024} KiB"
"""How large a file with a template may be to import it - the way the texts say it."""


def lt(language: SupportedLanguage, key: str, /, count: int | None = None, **variables: object) -> str:
    """Translate a key of the template library's locale domain."""
    return translate(language, f"{_DOMAIN}.{key}", count=count, **variables)


def error_text(language: SupportedLanguage, error: LibraryError) -> str:
    """The text that tells somebody why the library refused what they asked for."""
    return lt(language, f"errors.{error.value}", folders=MAX_FOLDERS_PER_OWNER, size=IMPORT_SIZE_TEXT)
