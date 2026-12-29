"""app.utils.memory_trim: glibc malloc_trim(0) helper."""

from unittest.mock import MagicMock

import pytest

from app.utils import memory_trim


@pytest.mark.unit
class TestReturnFreedMemory:
    def test_returns_false_without_loading_libc_off_glibc(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cdll = MagicMock()
        monkeypatch.setattr(memory_trim.platform, "libc_ver", lambda: ("", ""))
        monkeypatch.setattr(memory_trim.ctypes, "CDLL", cdll)

        assert memory_trim.return_freed_memory() is False
        cdll.assert_not_called()

    @pytest.mark.parametrize(("trim_result", "expected"), [(1, True), (0, False)])
    def test_calls_malloc_trim_zero_on_glibc(
        self, monkeypatch: pytest.MonkeyPatch, trim_result: int, expected: bool
    ) -> None:
        libc = MagicMock()
        libc.malloc_trim.return_value = trim_result
        cdll = MagicMock(return_value=libc)
        monkeypatch.setattr(memory_trim.platform, "libc_ver", lambda: ("glibc", "2.39"))
        monkeypatch.setattr(memory_trim.ctypes, "CDLL", cdll)

        assert memory_trim.return_freed_memory() is expected
        cdll.assert_called_once_with(None)
        libc.malloc_trim.assert_called_once_with(0)
