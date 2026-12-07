from datetime import datetime

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from core.db.base import Base
from core.discord_api.limits import MAX_SELECT_OPTION_LABEL


class ContainerTemplate(Base):
    """A saved `/container-builder` draft that can be reloaded later.

    One row per template. A template either belongs to a user (`guild_id` is `0`) - a personal template follows that
    user across every guild - or to a server (`user_id` is `0`), where the whole team can use it and nobody's leaving
    takes it away. `(user_id, guild_id, name)` is unique, which is the same as "unique per owner" for both. The
    library's folder is on the row as well; `folder_id` is `NULL` for a template that is in no folder.

    `components` holds the message's component tree as a JSON array of plain dicts
    (see the container builder's template serialization). It is always read and
    written as one whole unit and is never queried, joined or sorted on.
    """

    __tablename__ = "builder_container_templates"
    __table_args__ = (
        UniqueConstraint("user_id", "guild_id", "name", name="uq_container_builder_template_owner_name"),
        Index("ix_container_builder_templates_guild_id", "guild_id"),
        Index("ix_container_builder_templates_folder_id", "folder_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    folder_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("builder_template_folders.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(MAX_SELECT_OPTION_LABEL), nullable=False)
    icon: Mapped[str] = mapped_column(String(MAX_SELECT_OPTION_LABEL), nullable=False)
    components: Mapped[list[dict[str, object]]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
