"""Downloading the optional offline database: verification, cancel, no debris."""

from __future__ import annotations

import gzip
import threading
from pathlib import Path
from typing import Any

import pytest

from stratum_desktop import downloader
from stratum_desktop.downloader import (
    DownloadCancelled,
    DownloadError,
    describe_size,
    download,
    gzip_is_complete,
    verify_download,
)


class FakeResponse:
    """The tiny part of ``urlopen``'s response that ``download`` uses."""

    def __init__(
        self, chunks: list[bytes], length: int | None = None
    ) -> None:
        self._chunks = list(chunks)
        self.headers: dict[str, str] = (
            {"Content-Length": str(length)} if length is not None else {}
        )

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def read(self, _size: int) -> bytes:
        return self._chunks.pop(0) if self._chunks else b""


def fake_urlopen(
    monkeypatch: pytest.MonkeyPatch, response: FakeResponse
) -> None:
    monkeypatch.setattr(
        downloader.urllib.request,
        "urlopen",
        lambda _request, timeout=None: response,
    )


def test_a_good_download_is_renamed_only_after_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = b'{"id64": 1}\n'
    fake_urlopen(monkeypatch, FakeResponse([payload], len(payload)))
    target = tmp_path / "systems.jsonl"
    messages: list[str] = []

    result = download(
        "https://example.test/systems.jsonl",
        target,
        progress=lambda read, total, message: messages.append(message),
    )

    assert result == target
    assert target.read_bytes() == payload
    assert not target.with_name(target.name + ".part").exists()
    assert messages and "Скачано" in messages[-1]


def test_a_cancelled_download_removes_the_partial_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_urlopen(
        monkeypatch,
        FakeResponse([b"first", b"second", b"third"], 15),
    )
    target = tmp_path / "galaxy.json.gz"
    cancel = threading.Event()

    def progress(_read: int, _total: int | None, _message: str) -> None:
        cancel.set()

    with pytest.raises(DownloadCancelled):
        download(
            "https://example.test/galaxy.json.gz",
            target,
            progress=progress,
            cancel=cancel,
        )

    assert not target.exists()
    assert not target.with_name(target.name + ".part").exists()


def test_a_progress_callback_can_cancel_before_the_next_chunk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_urlopen(monkeypatch, FakeResponse([b"only"], 4))
    target = tmp_path / "dump.json"
    cancel = threading.Event()

    def progress(_read: int, _total: int | None, _message: str) -> None:
        cancel.set()

    with pytest.raises(DownloadCancelled):
        download(
            "https://example.test/dump.json",
            target,
            progress=progress,
            cancel=cancel,
        )

    assert not target.exists()


def test_a_short_file_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_urlopen(monkeypatch, FakeResponse([b"{}"], 100))
    target = tmp_path / "systems.json"

    with pytest.raises(DownloadError, match="недокачан"):
        download("https://example.test/systems.json", target)

    assert not target.exists()


def test_an_empty_response_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_urlopen(monkeypatch, FakeResponse([], 0))

    with pytest.raises(DownloadError, match="пустой"):
        download("https://example.test/systems.json", tmp_path / "x.json")


def test_only_http_and_file_urls_are_accepted(tmp_path: Path) -> None:
    with pytest.raises(DownloadError, match="http"):
        download("ftp://example.test/dump.gz", tmp_path / "dump.gz")
    with pytest.raises(DownloadError, match="http"):
        download("C:/dumps/galaxy.json.gz", tmp_path / "dump.gz")


def test_a_local_file_url_is_usable(tmp_path: Path) -> None:
    source = tmp_path / "source.json"
    source.write_text('{"id64": 7}\n', encoding="utf-8")
    target = tmp_path / "copied.json"

    result = download(source.as_uri(), target)

    assert result == target
    assert target.read_text(encoding="utf-8") == '{"id64": 7}\n'


def test_a_network_error_becomes_a_download_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(_request: Any, timeout: float | None = None) -> Any:
        raise OSError("нет сети")

    monkeypatch.setattr(downloader.urllib.request, "urlopen", explode)

    with pytest.raises(DownloadError, match="нет сети"):
        download("https://example.test/x.json", tmp_path / "x.json")


# --------------------------------------------------------------------------- #
# Verification
# --------------------------------------------------------------------------- #


def test_gzip_is_checked_by_its_signature(tmp_path: Path) -> None:
    good = tmp_path / "galaxy.json.gz"
    good.write_bytes(gzip.compress(b'{"id64": 1}\n'))
    verify_download(good)

    bad = tmp_path / "bad.json.gz"
    bad.write_bytes(b"not gzip at all")
    with pytest.raises(DownloadError, match="gzip"):
        verify_download(bad)


def test_json_is_checked_by_its_first_character(tmp_path: Path) -> None:
    good = tmp_path / "dump.json"
    good.write_text('  {"id64": 1}\n', encoding="utf-8")
    verify_download(good)

    bad = tmp_path / "bad.json"
    bad.write_text("<html>404</html>", encoding="utf-8")
    with pytest.raises(DownloadError, match="JSON"):
        verify_download(bad)


def test_an_empty_or_missing_file_is_refused(tmp_path: Path) -> None:
    empty = tmp_path / "empty.json"
    empty.write_bytes(b"")

    with pytest.raises(DownloadError, match="пустой"):
        verify_download(empty)
    with pytest.raises(DownloadError, match="не найден"):
        verify_download(tmp_path / "absent.json")


def test_a_complete_gzip_is_recognised(tmp_path: Path) -> None:
    path = tmp_path / "complete.json.gz"
    path.write_bytes(gzip.compress(b"x" * 10_000))

    assert gzip_is_complete(path) is True


def test_a_truncated_gzip_is_rejected(tmp_path: Path) -> None:
    payload = gzip.compress(b"x" * 100_000)
    path = tmp_path / "truncated.json.gz"
    path.write_bytes(payload[: len(payload) // 2])

    assert gzip_is_complete(path) is False


def test_sizes_are_described_for_a_human() -> None:
    assert describe_size(0) == "0 Б"
    assert describe_size(999) == "999 Б"
    assert describe_size(1024) == "1.0 КБ"
    assert describe_size(5 * 1024 * 1024) == "5.0 МБ"
