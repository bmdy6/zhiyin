import asyncio
import hashlib
import shutil
import sqlite3
import subprocess
from contextlib import contextmanager
from types import SimpleNamespace
from xml.etree.ElementTree import fromstring

import pytest

from zhiyin.server import create_server
from zhiyin.wechat import WeChatStore, import_wechat


def test_video_tool_requires_local_refresh_permission(tmp_path):
    for enabled in (True, False):
        server = create_server(store=WeChatStore(tmp_path), enable_wechat_refresh=enabled)
        assert ("read_chat_video" in {t.name for t in asyncio.run(server.list_tools())}) == enabled


@pytest.fixture
def clip(tmp_path):
    folder = tmp_path / "msg/video/2026-12"
    folder.mkdir(parents=True)
    path = folder / "clip.mp4"
    path.write_bytes(b"example")
    return path


def test_reject_swapped_or_missing_media(tmp_path, clip):
    from zhiyin.chat_video import verified_clip

    digest = hashlib.md5(clip.read_bytes(), usedforsecurity=False).hexdigest()
    with verified_clip(clip.parent, 7, {digest}) as f:
        assert f.read() == b"example"
    clip.write_bytes(b"changed")
    (tmp_path / "other").write_bytes(b"example")
    (clip.parent / "linked.mp4").symlink_to(tmp_path / "other")
    with pytest.raises(FileNotFoundError), verified_clip(clip.parent, 7, {digest}):
        pytest.fail("unrelated file")
    with pytest.raises(ValueError), verified_clip(clip.parent, 0, set()):
        pytest.fail("invalid metadata")


def test_video_message_scope_and_clip(monkeypatch, tmp_path, clip):
    from mcp.server.fastmcp import FastMCP

    from zhiyin import chat_video as video

    @contextmanager
    def snapshot(chat, chat_type):
        assert chat_type == "group"
        yield (
            sqlite3.connect(":memory:"),
            [{"id": "group", "code": "G1"}],
            {
                "group": [
                    {"id": "row", "line": 2, "type": 43, "time": 1797880000},
                    {"line": 1, "type": 3, "time": 1797880000},
                ]
            },
            None,
        )

    server = FastMCP("test")
    video.register_video(server, SimpleNamespace(snapshot=snapshot))

    def read(**kw):
        return asyncio.run(
            server.call_tool(
                "read_chat_video", {"chat": "G1", "chat_type": "group", "line": 2} | kw
            )
        )

    assert "not_unique_video" in read(line=1)[0].text
    assert "not_unique_video" in read(chat="G2")[0].text
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("ffmpeg required for decoding")
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=green:s=120x160:r=8:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=d=2",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            clip,
        ],
        check=True,
    )
    digest = hashlib.md5(clip.read_bytes(), usedforsecurity=False).hexdigest()

    def source(cid, stamp, kind, server_id):
        assert server_id is None
        assert (cid, stamp, kind) == ("group", 1797880000, 43)
        return tmp_path, fromstring(
            f'<msg><videomsg length="{clip.stat().st_size}" md5="{digest}"/></msg>'
        )

    monkeypatch.setattr(video, "message_xml", source)
    assert "out_of_range" in read(start_seconds=5)[0].text
    blocks = read(frames=2, audio_seconds=1)
    assert [b.type for b in blocks].count("image") == 2
    assert blocks[-1].type == "audio" and blocks[-1].mimeType == "audio/wav"
    assert str(tmp_path) not in blocks[0].text
    assert [b.type for b in read(frames=1)] == ["text", "image"]


def test_same_second_videos_keep_distinct_server_ids(tmp_path):
    from test_wechat import export, msg

    from zhiyin.chat_video import video_server_id
    from zhiyin.context import ChatContext

    store = WeChatStore(tmp_path / "state")
    root = tmp_path / "export"
    rows = [{**msg(1, "them", "[视频]", 43), "server_id": sid} for sid in [31, 32]]
    export(root, {"合成": rows})
    for _ in range(2):
        import_wechat(store, root)
        with ChatContext(store).snapshot("C1") as (db, contacts, messages, _):
            cid = contacts[0]["id"]
            assert [video_server_id(db, cid, x["id"]) for x in messages[cid]] == [31, 32]
