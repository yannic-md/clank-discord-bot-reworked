from types import ModuleType, SimpleNamespace

import pytest

from core.db.repositories.language import guild_language_repository, user_language_repository
from core.enums.language import DEFAULT_LANGUAGE, SupportedLanguage
from tests.db_support import FakeSession, compiled, sql, use_session


@pytest.mark.parametrize(
    ("module", "getter", "setter", "table"),
    [
        (guild_language_repository, "get_guild_language", "set_guild_language", "languages_guild"),
        (user_language_repository, "get_user_language", "set_user_language", "languages_user"),
    ],
)
class TestLanguageRepository:
    async def test_the_stored_language_is_returned(
        self, monkeypatch: pytest.MonkeyPatch, module: ModuleType, getter: str, setter: str, table: str
    ) -> None:
        session = use_session(
            monkeypatch, module, FakeSession(get_result=SimpleNamespace(language=SupportedLanguage.GERMAN))
        )

        language = await getattr(module, getter)(42)

        assert language is SupportedLanguage.GERMAN
        assert session.got[0][1] == 42

    async def test_the_default_language_is_used_until_one_is_stored(
        self, monkeypatch: pytest.MonkeyPatch, module: ModuleType, getter: str, setter: str, table: str
    ) -> None:
        use_session(monkeypatch, module, FakeSession(get_result=None))

        assert await getattr(module, getter)(42) is DEFAULT_LANGUAGE

    async def test_storing_a_language_inserts_or_updates_in_one_statement(
        self, monkeypatch: pytest.MonkeyPatch, module: ModuleType, getter: str, setter: str, table: str
    ) -> None:
        session = use_session(monkeypatch, module, FakeSession())

        await getattr(module, setter)(42, SupportedLanguage.GERMAN)

        (statement,) = session.statements
        assert sql(statement).startswith(f"INSERT INTO {table} (")
        assert sql(statement).endswith("ON DUPLICATE KEY UPDATE language = VALUES(language)")
        assert (
            compiled(statement).params["language"] == SupportedLanguage.GERMAN and 42 in compiled(statement).params.values()
        )
        assert session.commits == 1
