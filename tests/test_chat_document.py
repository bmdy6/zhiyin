import pytest

from zhiyin.chat_document import pdf_data, safe_url


def test_card_links():
    assert safe_url("https://example.org/a?i=2") == "https://example.org/a?i=2"
    for bad in ("file:///tmp/a", "https://x@y.com", "javascript:1", "https://a\\b", "https://a\nx"):
        assert not safe_url(bad)


def test_pdf_scope(tmp_path):
    folder = tmp_path / "msg/file/2026-12"
    folder.mkdir(parents=True)
    data = b"%PDF-test"
    (folder / "a.pdf").write_bytes(data)
    assert pdf_data(tmp_path, "2026-12", "a.pdf", len(data), "") == data
    (folder / "b.pdf").symlink_to(folder / "a.pdf")
    for name in ("b.pdf", "../2026-12/a.pdf", "/tmp/a.pdf", "a.txt"):
        with pytest.raises((OSError, ValueError)):
            pdf_data(tmp_path, "2026-12", name, len(data), "")
    for size, digest in [(1, ""), (len(data), "1" * 32)]:
        with pytest.raises(ValueError):
            pdf_data(tmp_path, "2026-12", "a.pdf", size, digest)


def test_wechat_article_discards_sharing_parameters():
    base = "https://mp.weixin.qq.com/s?__biz=abc&mid=1&idx=2&sn=sample"
    assert safe_url(base + "&sharer_shareinfo=private#rd") == base


def test_document_tool_requires_local_refresh_permission(tmp_path):
    import asyncio

    from zhiyin.server import create_server
    from zhiyin.wechat import WeChatStore

    for enabled in (True, False):
        s = create_server(store=WeChatStore(tmp_path), enable_wechat_refresh=enabled)
        assert ("read_chat_document" in {t.name for t in asyncio.run(s.list_tools())}) == enabled


def test_pdf_pages(monkeypatch):
    import subprocess
    from pathlib import Path

    from zhiyin.chat_document import extract

    def run(args, **kwargs):
        assert args[2:6] == ["-f", "3", "-l", "4"]
        Path(args[-1]).write_text("甲\f\f")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(Path, "is_file", lambda self: True)
    assert extract(b"test", 3, 2)["pages"] == [{"page": 3, "text": "甲"}, {"page": 4, "text": ""}]
