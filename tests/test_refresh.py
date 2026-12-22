import asyncio
import json
import subprocess
from pathlib import Path

import pytest
from test_wechat import export, msg

from zhiyin.context import ChatContext
from zhiyin.wechat import WeChatStore, import_wechat


def setup_refresh(tmp_path, monkeypatch, fail=None):
    from zhiyin import refresh

    profile = tmp_path / "profile.json"
    repo = tmp_path / "exporter"
    cli = repo / ".venv/bin/wechat-mac-export"
    cli.parent.mkdir(parents=True)
    cli.touch()
    source = tmp_path / "account/db_storage"
    source.mkdir(parents=True)
    key = tmp_path / "master.key"
    key.write_bytes(b"x" * 32)
    profile.write_text(
        json.dumps(
            {
                "repository": str(repo),
                "live_source": str(source),
                "key_file": str(key),
                "work_root": str(tmp_path / "work"),
            }
        )
    )
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        step = command[1]
        if step == fail:
            raise subprocess.CalledProcessError(1, command, stderr="PRIVATE KEY/CHAT")
        if step == "export":
            root = Path(command[command.index("--output") + 1])
            export(root, {"合成甲": [msg(0, "them", "旧消息"), msg(1, "them", "最新消息")]})
            manifest = root / "导出清单.json"
            data = json.loads(manifest.read_text())
            data["conversations"][0]["code"] = "A99"
            manifest.write_text(json.dumps(data))
        return subprocess.CompletedProcess(command, 0, stdout="{}", stderr="")

    monkeypatch.setattr(refresh.subprocess, "run", run)
    return profile, calls


def test_refresh_imports_latest_preserves_identity_and_is_repeatable(tmp_path, monkeypatch):
    from zhiyin.refresh import refresh_wechat

    profile, calls = setup_refresh(tmp_path, monkeypatch)
    store = WeChatStore(tmp_path / "state")
    old = tmp_path / "old"
    export(old, {"合成甲": [msg(0, "them", "旧消息")]})
    import_wechat(store, old)
    result = refresh_wechat(store, chat="C1", profile_path=profile)
    assert result["status"] == "ok" and result["inserted"] == 1
    assert result["scope"] == "selected" and result["exported_conversations"] == 1
    assert result["latest_message_time"] == "2026-01-01T09:01:00+08:00"
    assert [c[1] for c in calls] == ["snapshot", "verify", "export"]
    assert calls[-1][calls[-1].index("--chat") + 1] == "synthetic-1"
    assert len(ChatContext(store).search_messages("最新消息", chat="C1")) == 1
    assert refresh_wechat(store, chat="C1", profile_path=profile)["inserted"] == 0


def test_verify_failure_never_exports_or_imports_and_is_sanitized(tmp_path, monkeypatch):
    from zhiyin.refresh import refresh_wechat

    profile, calls = setup_refresh(tmp_path, monkeypatch, fail="verify")
    store = WeChatStore(tmp_path / "state")
    result = refresh_wechat(store, chat="合成甲", profile_path=profile)
    assert result["status"] == "error" and result["stage"] == "verify"
    assert [c[1] for c in calls] == ["snapshot", "verify"]
    assert "PRIVATE" not in str(result)
    assert not store._path("wechat.sqlite3").exists()


def test_all_scope_is_explicit_and_empty_scope_is_rejected(tmp_path, monkeypatch):
    from zhiyin.refresh import refresh_wechat

    profile, calls = setup_refresh(tmp_path, monkeypatch)
    store = WeChatStore(tmp_path / "state")
    with pytest.raises(ValueError):
        refresh_wechat(store, profile_path=profile)
    with pytest.raises(ValueError):
        refresh_wechat(store, chat="甲", all_chats=True, profile_path=profile)
    assert not calls
    result = refresh_wechat(store, all_chats=True, profile_path=profile)
    assert result["scope"] == "all" and "--include-groups" in calls[-1]


def test_tool_is_opt_in_and_marks_writes(tmp_path):
    from zhiyin.server import create_server

    store = WeChatStore(tmp_path / "state")
    assert "refresh_wechat" not in {
        t.name for t in asyncio.run(create_server(store=store).list_tools())
    }
    store._write("config.toml", "enable_wechat_refresh = true\n")
    server = create_server(store=store)
    tool = next(t for t in asyncio.run(server.list_tools()) if t.name == "refresh_wechat")
    assert tool.annotations.readOnlyHint is False
    assert "刷新" in server.instructions


def test_mcp_returns_structured_refresh_result(tmp_path, monkeypatch):
    import zhiyin.server as server_module

    monkeypatch.setattr(server_module, "refresh_local_wechat", lambda *a, **k: {"status": "ok"})
    server = server_module.create_server(
        store=WeChatStore(tmp_path / "state"), enable_wechat_refresh=True
    )
    result = asyncio.run(server.call_tool("refresh_wechat", {"chat": "合成甲"}))
    assert isinstance(result, tuple) and result[1] == {"status": "ok"}


def test_recent_images_keep_full_message_history(tmp_path, monkeypatch):
    from zhiyin.refresh import refresh_wechat

    profile, calls = setup_refresh(tmp_path, monkeypatch)
    store = WeChatStore(tmp_path / "state")
    result = refresh_wechat(store, chat="合成甲", profile_path=profile,
                            include_images=True, images_since=100)
    assert result["status"] == "ok"
    assert calls[-1][-2:] == ["--images-since", "100"]
    assert "--since" not in calls[-1]
    with pytest.raises(ValueError):
        refresh_wechat(store, chat="合成甲", images_since=100, profile_path=profile)
