from datetime import datetime

from sqlalchemy import JSON, BigInteger, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from core.db.base import Base
from core.db.columns import string_enum
from core.discord_api.limits import MAX_MESSAGE_CONTENT
from core.enums.global_chat import RulesKind
from core.enums.language import SupportedLanguage


class GlobalChatRules(Base):
    """The rules of the Global-Chat in one language, if the Global-Team replaced the built-in text with rules of their own.

    The Global-Team builds them in the container builder or the embed builder: `components` holds the stored component
    tree of a container, or the embeds as they come from Discord (with the text of the message in `content`). A language
    without a row shows the built-in rules.
    """

    __tablename__ = "global_chat_rules"

    language: Mapped[SupportedLanguage] = mapped_column(
        string_enum(SupportedLanguage, length=8), primary_key=True, autoincrement=False
    )
    kind: Mapped[RulesKind] = mapped_column(
        string_enum(RulesKind, length=16), nullable=False, server_default=RulesKind.CONTAINER.value
    )
    content: Mapped[str] = mapped_column(String(MAX_MESSAGE_CONTENT), nullable=False, server_default="")
    components: Mapped[list[dict[str, object]]] = mapped_column(JSON, nullable=False)
    set_by: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
