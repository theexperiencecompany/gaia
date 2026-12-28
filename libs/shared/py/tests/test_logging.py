"""Tests for shared.py.logging — configure_loguru, configure_file_logging, get_contextual_logger, JSON format."""

from collections.abc import Callable
from datetime import UTC, datetime
import io
import json
import logging
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Literal, cast
from unittest.mock import MagicMock, patch

import pytest

if TYPE_CHECKING:
    from loguru import Message

import shared.py.logging as logging_mod
from shared.py.logging import (
    LOG_CONFIG,
    _build_json_entry,
    _json_file_sink_factory,
    _json_stdout_sink,
    configure_file_logging,
    configure_loguru,
    get_contextual_logger,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_configured_flags():
    """Reset module-level guards so each test can reconfigure."""
    original_loguru = logging_mod._LOGURU_CONFIGURED
    original_file = logging_mod._FILE_LOGGING_CONFIGURED
    logging_mod._LOGURU_CONFIGURED = False
    logging_mod._FILE_LOGGING_CONFIGURED = False
    yield
    logging_mod._LOGURU_CONFIGURED = original_loguru
    logging_mod._FILE_LOGGING_CONFIGURED = original_file


@pytest.fixture
def mock_logger():
    """Provide a fully mocked loguru logger for isolated unit tests."""
    with patch.object(logging_mod, "logger") as mocked:
        mocked.remove = MagicMock()
        mocked.configure = MagicMock()
        mocked.add = MagicMock(return_value=1)
        mocked.level = MagicMock()
        mocked.bind = MagicMock(return_value=mocked)
        yield mocked


# ---------------------------------------------------------------------------
# configure_loguru
# ---------------------------------------------------------------------------


class TestConfigureLoguru:
    """Tests for the configure_loguru function."""

    def test_returns_logger_instance(self, mock_logger: MagicMock):
        result = configure_loguru()
        assert result is mock_logger

    def test_idempotent_second_call_skips(self, mock_logger: MagicMock):
        configure_loguru()
        mock_logger.remove.assert_called_once()

        # Second call — the flag is already True
        configure_loguru()
        # remove() should still have been called only once
        mock_logger.remove.assert_called_once()

    def test_removes_default_handler(self, mock_logger: MagicMock):
        configure_loguru()
        mock_logger.remove.assert_called_once()

    def test_configures_extra_with_default_logger_name(self, mock_logger: MagicMock):
        configure_loguru()
        mock_logger.configure.assert_called_once_with(
            extra={"logger_name": "APP", "worker": "main", "fields": ""},
            patcher=logging_mod._worker_name_patcher,
        )

    def test_registers_custom_levels(self, mock_logger: MagicMock):
        configure_loguru()
        level_calls = mock_logger.level.call_args_list
        level_names = [c.args[0] for c in level_calls]
        assert "AUDIT" in level_names
        assert "SECURITY" in level_names

    def test_console_mode_writes_to_the_stderr_of_the_moment(
        self, mock_logger: MagicMock, monkeypatch: pytest.MonkeyPatch
    ):
        """A stream bound at configure time is closed under a later test session."""
        with patch.dict(LOG_CONFIG, {"format_mode": "console"}):
            configure_loguru()
        sink = mock_logger.add.call_args_list[0].args[0]
        now = io.StringIO()
        monkeypatch.setattr(sys, "stderr", now)

        sink("a line\n")

        assert now.getvalue() == "a line\n"

    def test_json_mode_adds_json_sink(self, mock_logger: MagicMock):
        with patch.dict(LOG_CONFIG, {"format_mode": "json"}):
            configure_loguru()
        first_add = mock_logger.add.call_args_list[0]
        assert first_add.args[0] is _json_stdout_sink

    def test_root_logger_owns_the_only_handler(self, mock_logger: MagicMock):
        configure_loguru()
        root = logging.getLogger()
        assert [type(h).__name__ for h in root.handlers] == ["_InterceptHandler"]
        assert root.level == logging.getLevelNamesMapping()[logging_mod.THIRD_PARTY_LOG_LEVEL]

    def test_owned_namespaces_propagate_to_root(self, mock_logger: MagicMock):
        configure_loguru()
        for name in logging_mod._OWNED_LOG_NAMESPACES:
            owned = logging.getLogger(name)
            assert owned.handlers == []
            assert owned.propagate is True
            assert owned.level == logging.getLevelNamesMapping()[LOG_CONFIG["level"]]

    def test_no_access_log_is_honored(self, mock_logger: MagicMock):
        """Uvicorn --no-access-log clears the logger; re-attaching would undo the flag."""
        access = logging.getLogger("uvicorn.access")
        access.handlers.clear()
        access.propagate = False

        configure_loguru()

        assert access.handlers == []
        assert access.propagate is False
        assert access.hasHandlers() is False

    def test_access_log_left_enabled_is_routed_through_root(self, mock_logger: MagicMock):
        """With access logging on, uvicorn's own stream handler is still replaced."""
        access = logging.getLogger("uvicorn.access")
        access.handlers = [logging.StreamHandler(sys.stdout)]
        access.propagate = False

        configure_loguru()

        assert access.handlers == []
        assert access.propagate is True


# ---------------------------------------------------------------------------
# configure_file_logging
# ---------------------------------------------------------------------------


class TestConfigureFileLogging:
    """Tests for configure_file_logging."""

    def test_creates_log_directory(self, tmp_path: Path, mock_logger: MagicMock):
        log_dir = tmp_path / "custom_logs"
        configure_file_logging(log_dir)
        assert log_dir.exists()

    def test_idempotent(self, tmp_path: Path, mock_logger: MagicMock):
        configure_file_logging(tmp_path)
        call_count = mock_logger.add.call_count
        # Reset flag manually since fixture resets before test — but the function
        # set it internally so second call should be skipped
        logging_mod._FILE_LOGGING_CONFIGURED = True
        configure_file_logging(tmp_path)
        assert mock_logger.add.call_count == call_count

    def test_adds_four_sinks(self, tmp_path: Path, mock_logger: MagicMock):
        configure_file_logging(tmp_path)
        # general, error, json (callable), critical
        assert mock_logger.add.call_count == 4

    def test_default_log_dir_from_config(self, mock_logger: MagicMock):
        with patch.dict(LOG_CONFIG, {"log_dir": "/tmp/claude/test_logs"}):
            with patch.object(Path, "mkdir"):
                configure_file_logging(None)
            first_add = mock_logger.add.call_args_list[0]
            # The path should be based on the config value
            assert "/tmp/claude/test_logs" in str(first_add.args[0])

    def test_accepts_string_path(self, tmp_path: Path, mock_logger: MagicMock):
        configure_file_logging(str(tmp_path))
        assert mock_logger.add.call_count == 4

    @pytest.mark.regression
    def test_an_error_file_never_writes_a_failing_frames_locals(self, tmp_path: Path):
        real = logging_mod.logger
        real_add = cast("Callable[..., int]", real.add)
        added: list[int] = []

        def add(*args: object, **kwargs: object) -> int:
            added.append(real_add(*args, **kwargs))
            return added[-1]

        with (
            patch.dict(LOG_CONFIG, {"format_mode": "text", "diagnose": False}),
            patch.object(logging_mod, "logger", SimpleNamespace(add=add)),
        ):
            configure_file_logging(tmp_path)
        held = f"gho_decrypted-in-{tmp_path.name}"
        try:
            try:
                raise RuntimeError(f"connect failed after {len(held)} chars")
            except RuntimeError:
                real.exception("connect failed")
        finally:
            for handler_id in added:
                real.remove(handler_id)

        written = "".join(p.read_text() for p in tmp_path.glob("errors-*.log"))
        assert "connect failed" in written
        assert held not in written


# ---------------------------------------------------------------------------
# get_contextual_logger
# ---------------------------------------------------------------------------


class TestGetContextualLogger:
    """Tests for get_contextual_logger."""

    def test_returns_bound_logger(self, mock_logger: MagicMock):
        result = get_contextual_logger("auth")
        mock_logger.bind.assert_called_once_with(logger_name="AUTH")
        assert result is mock_logger.bind.return_value

    def test_name_truncated_to_seven_chars(self, mock_logger: MagicMock):
        get_contextual_logger("a_very_long_name")
        _, kwargs = mock_logger.bind.call_args
        assert kwargs["logger_name"] == "A_VERY_"

    def test_name_uppercased(self, mock_logger: MagicMock):
        get_contextual_logger("database")
        _, kwargs = mock_logger.bind.call_args
        assert kwargs["logger_name"] == "DATABAS"

    def test_extra_context_forwarded(self, mock_logger: MagicMock):
        get_contextual_logger("api", user_id=42, request_id="abc")
        _, kwargs = mock_logger.bind.call_args
        assert kwargs["user_id"] == 42
        assert kwargs["request_id"] == "abc"

    def test_short_name_not_padded(self, mock_logger: MagicMock):
        get_contextual_logger("db")
        _, kwargs = mock_logger.bind.call_args
        assert kwargs["logger_name"] == "DB"


# ---------------------------------------------------------------------------
# _build_json_entry
# ---------------------------------------------------------------------------


class TestBuildJsonEntry:
    """Tests for the _build_json_entry JSON serializer."""

    @staticmethod
    def _make_record(
        message: str = "test",
        level_name: str = "INFO",
        extra: dict | None = None,
        exception: object = None,
    ) -> Any:
        # The keys the serializer reads; loguru alone builds a whole Record.
        return {
            "time": datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC),
            "level": SimpleNamespace(name=level_name),
            "message": message,
            "module": "test_module",
            "line": 42,
            "extra": {"logger_name": "TEST", **(extra or {})},
            "exception": exception,
        }

    def test_produces_valid_json(self):
        record = self._make_record()
        line = _build_json_entry(record)
        parsed = json.loads(line)
        assert parsed["level"] == "INFO"
        assert parsed["message"] == "test"
        assert parsed["logger"] == "TEST"
        assert parsed["module"] == "test_module"
        assert parsed["line"] == 42

    def test_ends_with_newline(self):
        record = self._make_record()
        assert _build_json_entry(record).endswith("\n")

    def test_extra_keys_merged(self):
        record = self._make_record(extra={"user_id": 123, "request_id": "abc"})
        parsed = json.loads(_build_json_entry(record))
        assert parsed["user_id"] == 123
        assert parsed["request_id"] == "abc"
        # logger_name itself should not leak into top-level
        assert "logger_name" not in parsed

    def test_exception_serialized(self):
        exc = SimpleNamespace(type=ValueError, value=ValueError("bad input"))
        record = self._make_record(exception=exc)
        parsed = json.loads(_build_json_entry(record))
        assert parsed["exception"]["type"] == "ValueError"
        assert "bad input" in parsed["exception"]["value"]

    def test_exception_none_fields(self):
        exc = SimpleNamespace(type=None, value=None)
        record = self._make_record(exception=exc)
        parsed = json.loads(_build_json_entry(record))
        assert parsed["exception"]["type"] is None
        assert parsed["exception"]["value"] is None

    def test_no_exception_field_when_none(self):
        record = self._make_record(exception=None)
        parsed = json.loads(_build_json_entry(record))
        assert "exception" not in parsed

    def test_non_serializable_defaults_to_str(self):
        record = self._make_record(extra={"weird": object()})
        # Should not raise — default=str handles it
        line = _build_json_entry(record)
        parsed = json.loads(line)
        assert isinstance(parsed["weird"], str)

    def test_time_is_isoformat(self):
        record = self._make_record()
        parsed = json.loads(_build_json_entry(record))
        assert "2025-01-01" in parsed["time"]


# ---------------------------------------------------------------------------
# _json_stdout_sink
# ---------------------------------------------------------------------------


class TestJsonStdoutSink:
    """Tests for _json_stdout_sink."""

    def test_writes_to_stdout(self):
        record = TestBuildJsonEntry._make_record()
        message = cast("Message", SimpleNamespace(record=record))

        with patch.object(sys, "stdout") as mock_stdout:
            mock_stdout.write = MagicMock()
            mock_stdout.flush = MagicMock()
            _json_stdout_sink(message)
            mock_stdout.write.assert_called_once()
            mock_stdout.flush.assert_called_once()

            written = mock_stdout.write.call_args.args[0]
            assert json.loads(written)["message"] == "test"


# ---------------------------------------------------------------------------
# _json_file_sink_factory
# ---------------------------------------------------------------------------


class TestJsonFileSinkFactory:
    """Tests for _json_file_sink_factory."""

    def test_creates_file_and_writes(self, tmp_path: Path):
        sink = _json_file_sink_factory(tmp_path)
        record = TestBuildJsonEntry._make_record()
        message = cast("Message", SimpleNamespace(record=record))

        sink(message)

        files = list(tmp_path.glob("structured-*.json"))
        assert len(files) == 1
        content = files[0].read_text()
        parsed = json.loads(content.strip())
        assert parsed["message"] == "test"

    def test_appends_to_same_file(self, tmp_path: Path):
        sink = _json_file_sink_factory(tmp_path)
        record = TestBuildJsonEntry._make_record()
        message = cast("Message", SimpleNamespace(record=record))

        sink(message)
        sink(message)

        files = list(tmp_path.glob("structured-*.json"))
        assert len(files) == 1
        lines = files[0].read_text().strip().split("\n")
        assert len(lines) == 2


# ---------------------------------------------------------------------------
# InterceptHandler (integration through configure_loguru)
# ---------------------------------------------------------------------------


class TestInterceptHandler:
    """Test the stdlib InterceptHandler installed by configure_loguru."""

    @staticmethod
    def _record(name: str) -> logging.LogRecord:
        return logging.LogRecord(
            name=name,
            level=logging.ERROR,
            pathname="test.py",
            lineno=1,
            msg="broker is down",
            args=(),
            exc_info=None,
        )

    def test_app_namespace_intercepted(self, mock_logger: MagicMock):
        configure_loguru()
        handler = logging.getLogger().handlers[0]
        handler.emit(self._record("app.services.chat"))
        mock_logger.bind.assert_called_with(logger_name="CHAT")

    def test_third_party_namespace_intercepted(self, mock_logger: MagicMock):
        """The old allowlist dropped these on the floor; they must reach the sink."""
        configure_loguru()
        handler = logging.getLogger().handlers[0]
        handler.emit(self._record("aiormq.connection"))
        mock_logger.bind.assert_called_with(logger_name="AIORMQ")

    def test_uvicorn_namespace_mapped(self, mock_logger: MagicMock):
        configure_loguru()
        handler = logging.getLogger().handlers[0]
        handler.emit(self._record("uvicorn.error"))
        mock_logger.bind.assert_called_with(logger_name="UVICORN")

    def test_a_trace_export_failure_is_logged_as_otel(self, mock_logger: MagicMock):
        """The exporter's failure says tracing is down, so it stays visible in Loki."""
        configure_loguru()

        exporter = logging.getLogger("opentelemetry.exporter.otlp.proto.http.trace_exporter")
        # Only terminal failures: the per-retry warnings would flood Loki.
        assert not exporter.isEnabledFor(logging.WARNING)

        exporter.error("Failed to export span batch code: %s, reason: %s", 502, "Bad Gateway")
        mock_logger.bind.assert_called_once_with(logger_name="OTEL")


# ---------------------------------------------------------------------------
# LOG_CONFIG defaults
# ---------------------------------------------------------------------------


class TestLogConfig:
    """Test that LOG_CONFIG has expected defaults."""

    def test_default_level(self):
        # The config reads from env but falls back
        assert "level" in LOG_CONFIG

    def test_default_format_mode(self):
        assert LOG_CONFIG["format_mode"] in ("console", "json")

    def test_format_keys_present(self):
        assert "console" in LOG_CONFIG["format"]
        assert "file" in LOG_CONFIG["format"]
        assert "json" in LOG_CONFIG["format"]


class TestHashLogIdentifier:
    """Same digest as hashLogIdentifier in the bots, so user_hash joins across surfaces."""

    def test_a_keyed_hash_matches_the_bots(self) -> None:
        assert logging_mod.hash_log_identifier("123456789", "s3cret") == "h_d374762a95f913ec"

    def test_an_unkeyed_hash_matches_the_bots(self) -> None:
        assert logging_mod.hash_log_identifier(123456789, None) == "h_15e2b0d3c33891eb"


class TestTextShape:
    """User-written text is logged by size and a keyed hash, never its words."""

    def test_a_keyed_shape_carries_the_length_and_hash(self) -> None:
        assert logging_mod.text_shape("123456789", "s3cret") == {
            "length": 9,
            "hash": "h_d374762a95f913ec",
        }

    def test_without_a_key_only_the_length_is_recorded(self) -> None:
        # An unkeyed digest of a short phrase is reversed by hashing guesses.
        assert logging_mod.text_shape("123456789", None) == {"length": 9}


class TestReadableSinksCarryFields:
    @pytest.mark.parametrize("format_name", ["console", "file"])
    def test_a_log_lines_structured_fields_appear_in_the_readable_line(
        self, format_name: Literal["console", "file"]
    ) -> None:
        from loguru import logger

        out = io.StringIO()
        sink_id = logger.add(
            out, format=LOG_CONFIG["format"][format_name], colorize=False, level="ERROR"
        )
        try:
            logger.patch(logging_mod._worker_name_patcher).bind(logger_name="T").error(
                "Error connecting for", provider="gmail", error="Auth config not found"
            )
        finally:
            logger.remove(sink_id)

        line = out.getvalue()
        assert "provider='gmail'" in line
        assert "error='Auth config not found'" in line
        assert "logger_name" not in line
