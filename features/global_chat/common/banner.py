from discord import MediaGalleryItem
from discord.ui import MediaGallery

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat import config


def banner_gallery(language: SupportedLanguage) -> MediaGallery | None:
    """The picture of the Global-Chat, to show under a message; `None` while `BANNER_URL` is not set."""
    if not config.BANNER_URL:
        return None

    return MediaGallery(MediaGalleryItem(config.BANNER_URL, description=translate(language, "global_chat.banner.alt")))
