from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from core.db.base import Base


class TemplateUserState(Base):
    """What one user keeps for one template of the library: whether it is a favourite and when it was last used.

    The two kinds of template live in two tables, so a template is addressed by `(kind, template_id)` instead of by a
    foreign key; the library removes the rows of a template when it deletes the template. The state belongs to the
    user, also for the templates of a server: everybody has their own favourites.
    """

    __tablename__ = "builder_template_user_state"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    template_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    favourite: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="0")
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
