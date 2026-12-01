import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from core.setup import logger as logger_module

# noinspection PyProtectedMember
from core.setup.logger import TrimmingFileHandler, _ExceptionFilter, setup_db_logging, setup_logging


def _record(message: str = "hello", *, exc_info: bool = False) -> logging.LogRecord:
    info = None
    if exc_info:
        try:
            raise RuntimeError("boom")
        except RuntimeError:
            import sys

            info = sys.exc_info()
    return logging.LogRecord("discord", logging.INFO, __file__, 1, message, None, info)


def test_a_filter_keeps_either_the_records_with_an_exception_or_those_without() -> None:
    with_exception, without = _record(exc_info=True), _record()

    keep_exceptions = _ExceptionFilter(keep_exceptions=True)
    keep_others = _ExceptionFilter(keep_exceptions=False)

    assert keep_exceptions.filter(with_exception) and not keep_exceptions.filter(without)
    assert keep_others.filter(without) and not keep_others.filter(with_exception)


# ------------------------------------------------------------------ the file that trims itself


def _handler(tmp_path: Path, max_bytes: int) -> TrimmingFileHandler:
    handler = TrimmingFileHandler(tmp_path / "test.log", max_bytes=max_bytes, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(message)s"))
    return handler


def test_records_are_appended_to_the_file(tmp_path: Path) -> None:
    handler = _handler(tmp_path, max_bytes=10_000)

    handler.emit(_record("first"))
    handler.emit(_record("second"))
    handler.close()

    assert (tmp_path / "test.log").read_text(encoding="utf-8").splitlines() == ["first", "second"]


def test_a_file_that_reached_its_limit_loses_its_oldest_lines_and_keeps_the_newest(tmp_path: Path) -> None:
    handler = _handler(tmp_path, max_bytes=400)

    for number in range(100):
        handler.emit(_record(f"line {number:03d} " + "x" * 20))
    handler.close()

    lines = (tmp_path / "test.log").read_text(encoding="utf-8").splitlines()
    assert (tmp_path / "test.log").stat().st_size <= 400 + 40  # never much beyond the limit
    assert lines[-1].startswith("line 099") and not any(line.startswith("line 000") for line in lines)
    assert all(line.startswith("line ") for line in lines)  # the cut is made at a line, not in the middle of one


def test_a_file_that_is_not_beyond_half_the_limit_is_emptied_by_a_trim(tmp_path: Path) -> None:
    handler = _handler(tmp_path, max_bytes=1000)
    handler.emit(_record("short"))

    handler._trim()  # only ever done when the file is full: here it is not, so there is nothing worth keeping
    handler.close()

    assert (tmp_path / "test.log").read_text(encoding="utf-8") == ""


def test_a_handler_that_was_closed_opens_its_file_again_when_it_has_to_write(tmp_path: Path) -> None:
    handler = _handler(tmp_path, max_bytes=10_000)
    handler.emit(_record("before"))
    handler.close()
    handler.stream = None

    handler.emit(_record("after"))
    handler.close()

    assert "after" in (tmp_path / "test.log").read_text(encoding="utf-8")


def test_a_record_that_cannot_be_written_is_reported_to_the_logging_system_not_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    handler = _handler(tmp_path, max_bytes=10_000)
    handled: list[logging.LogRecord] = []
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(handler, "handleError", handled.append)
    monkeypatch.setattr(handler, "_current_size", lambda: (_ for _ in ()).throw(OSError("disk gone")))

    record = _record("lost")
    handler.emit(record)
    handler.close()

    assert handled == [record]


# ------------------------------------------------------------------ the loggers that are set up


@pytest.fixture
def clean_loggers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The log files go to a temporary folder, and the loggers are as they were afterwards."""
    monkeypatch.setattr(logger_module, "LOG_DIR", tmp_path / "logs")
    saved = {
        name: (logging.getLogger(name).handlers[:], logging.getLogger(name).level, logging.getLogger(name).propagate)
        for name in ("discord", "sqlalchemy.engine")
    }
    yield
    for name, (handlers, level, propagate) in saved.items():
        target = logging.getLogger(name)
        for handler in target.handlers[:]:
            if handler not in handlers:
                handler.close()
        target.handlers[:] = handlers
        target.setLevel(level)
        target.propagate = propagate


def test_the_discord_logger_writes_records_to_one_file_and_errors_to_another(tmp_path: Path, clean_loggers: None) -> None:
    logger = setup_logging()

    logger.info("plain line")
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        logger.exception("an error")
    for handler in logger.handlers:
        handler.flush()

    discord_log = (tmp_path / "logs" / "discord.log").read_text(encoding="utf-8")
    errors_log = (tmp_path / "logs" / "errors.log").read_text(encoding="utf-8")
    assert logger.name == "discord" and logger.level == logging.INFO
    assert "plain line" in discord_log and "an error" not in discord_log
    assert "an error" in errors_log and "RuntimeError: boom" in errors_log and "plain line" not in errors_log
    assert "[INFO    ] discord: plain line" in discord_log


def test_the_database_queries_get_a_file_of_their_own(tmp_path: Path, clean_loggers: None) -> None:
    logger = setup_db_logging()

    logging.getLogger("sqlalchemy.engine.Engine").info("SELECT 1")
    for handler in logger.handlers:
        handler.flush()

    assert logger.name == "sqlalchemy.engine" and logger.propagate is False and logger.level == logging.INFO
    assert "SELECT 1" in (tmp_path / "logs" / "db_queries.log").read_text(encoding="utf-8")
