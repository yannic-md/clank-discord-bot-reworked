from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from core.db.base import Base


class TemplateUsage(Base):
    """A place that keeps a snapshot of a template, so that deleting the template can warn about it - and the snapshot
    can be refreshed ("update everywhere").

    `module` names what holds the snapshot (e.g. `interactive`) and `reference` where inside it (e.g. `item:12`); both
    are opaque to the library, the module that registered them knows what they mean.
    """

    __tablename__ = "builder_template_usages"
    __table_args__ = (
        UniqueConstraint("kind", "template_id", "module", "reference", name="uq_builder_template_usage"),
        Index("ix_builder_template_usages_template", "kind", "template_id"),
        Index("ix_builder_template_usages_guild_id", "guild_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    template_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    module: Mapped[str] = mapped_column(String(32), nullable=False)
    reference: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
