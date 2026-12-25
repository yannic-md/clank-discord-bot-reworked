from collections.abc import Iterable
from types import ModuleType
from typing import Any

import pytest
from sqlalchemy.dialects import mysql
from sqlalchemy.sql.compiler import SQLCompiler


class FakeResult:
    """What `session.execute` returns for a statement that changes rows."""

    def __init__(self, rowcount: int) -> None:
        self.rowcount = rowcount


class FakeSession:
    """The part of `AsyncSession` the repositories use. `get` answers `get_result`, `scalar` answers `scalar_result`,
    `scalars` iterates `scalars_result`, and `execute` reports `rowcount` changed rows (or iterates `rows`, for a
    `select` of several columns)."""

    def __init__(
        self,
        *,
        get_result: object = None,
        scalar_result: object = None,
        scalars_result: Iterable[object] = (),
        rows: Iterable[object] = (),
        rowcount: int = 1,
    ) -> None:
        self.get_result = get_result
        self.scalar_result = scalar_result
        self.scalars_result = list(scalars_result)
        self.rows = list(rows)
        self.rowcount = rowcount
        self.statements: list[Any] = []
        self.got: list[tuple[type, object]] = []
        self.get_options: list[dict[str, object]] = []
        self.added: list[Any] = []
        self.commits = 0
        self.next_id = 1000

    async def get(self, model: type, key: object, **options: object) -> object:
        """The row `get_result`, remembering what was asked for (and how)."""
        self.got.append((model, key))
        self.get_options.append(options)
        return self.get_result

    async def scalar(self, statement: object) -> object:
        """`scalar_result`."""
        self.statements.append(statement)
        return self.scalar_result

    async def scalars(self, statement: object) -> list[object]:
        """`scalars_result`."""
        self.statements.append(statement)
        return self.scalars_result

    async def execute(self, statement: object) -> Any:
        """The rows of a `select`, or the number of rows a statement changed."""
        self.statements.append(statement)
        return self.rows if self.rows else FakeResult(self.rowcount)

    def add(self, row: Any) -> None:
        """Remember the row that is to be stored."""
        self.added.append(row)

    async def commit(self) -> None:
        """Count the commit, and give the added rows the id the database would."""
        self.commits += 1
        for row in self.added:
            if getattr(row, "id", None) is None:
                row.id = self.next_id
                self.next_id += 1


class _SessionContext:
    """What `async_session()` returns: an async context manager around the fake session."""

    def __init__(self, session: FakeSession) -> None:
        self.session = session

    async def __aenter__(self) -> FakeSession:
        return self.session

    async def __aexit__(self, *exc_info: object) -> None:
        return None


def use_session(monkeypatch: pytest.MonkeyPatch, module: ModuleType, session: FakeSession) -> FakeSession:
    """Make `module` take its database sessions from `session`."""
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(module, "async_session", lambda: _SessionContext(session))
    return session


def compiled(statement: Any) -> SQLCompiler:
    """The statement as MySQL receives it: its text in `str(...)`, its values in `.params`."""
    return statement.compile(dialect=mysql.dialect())


def sql(statement: Any) -> str:
    """The text of the statement in one line."""
    return " ".join(str(compiled(statement)).split())
