from datetime import datetime

from sqlalchemy import BigInteger, DateTime, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from core.db.base import Base
from core.discord_api.limits import MAX_SELECT_OPTION_LABEL


class TemplateFolder(Base):
    """A folder of the template library, shared by the embed and the container templates of its owner.

    Folders have one level only. Like the templates they hold, a folder is owned either by a user (`guild_id` is `0`)
    or by a server (`user_id` is `0`); see `core.db.repositories.template_library.owners`. Deleting a folder leaves its
    templates in place: their `folder_id` is set to `NULL` by the database, which is the built-in "Unsorted" folder.
    """

    __tablename__ = "builder_template_folders"
    __table_args__ = (UniqueConstraint("user_id", "guild_id", "name", name="uq_builder_template_folder_owner_name"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    name: Mapped[str] = mapped_column(String(MAX_SELECT_OPTION_LABEL), nullable=False)
    emoji: Mapped[str] = mapped_column(String(MAX_SELECT_OPTION_LABEL), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
