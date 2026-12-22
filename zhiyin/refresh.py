"""Explicit local export refresh; ordinary context queries never invoke this module."""

import fcntl
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from zhiyin.wechat import WeChatStore, import_wechat

PROFILE = Path.home() / ".config/wechat-mac-export/profile.json"


def _existing(store):
    with store.read_existing() as db:
        if db is None:
            return {}
        return {
            row["id"]: dict(row)
            for row in db.execute(
                "SELECT c.*, g.groups_json FROM contacts c "
                "LEFT JOIN chat_groups g ON g.contact_id=c.id"
            )
        }


def _preserve_metadata(store, output):
    """Raw export rank is not a stable private contact code or relationship."""
    existing = _existing(store)
    path = output / "导出清单.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    for entry in manifest["conversations"]:
        cid = entry["conversation_id"]
        if cid in existing:
            old = existing[cid]
            entry.update(code=old["code"], relationship=old["relationship"])
            entry["groups"] = json.loads(old["groups_json"] or "[]")
        else:
            prefix = "G" if cid.endswith("@chatroom") else "C"
            entry["code"] = prefix + hashlib.sha256(cid.encode()).hexdigest()[:12].upper()
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return manifest["conversations"]


def refresh_wechat(
    store: WeChatStore,
    chat: str | None = None,
    *,
    chat_type: str = "private",
    all_chats: bool = False,
    include_images: bool = False,
    images_since: int | None = None,
    profile_path: Path = PROFILE,
) -> dict:
    """Snapshot, authenticate, export and incrementally import only explicit scope."""
    if all_chats == bool(chat and chat.strip()):
        raise ValueError("指定一个会话，或显式设置 all_chats=true；两者不可同时使用")
    if chat_type not in {"private", "group"}:
        raise ValueError("chat_type 须为 private 或 group")
    if images_since is not None and (not include_images or images_since < 0):
        raise ValueError("images_since 需要开启图片并提供非负 Unix 秒")
    scope = "all" if all_chats else "selected"
    stage = "configuration"
    try:
        profile = json.loads(profile_path.read_text(encoding="utf-8"))
        repo_cli = (
            Path(profile["repository"]).expanduser() / ".venv/bin/wechat-mac-export"
            if profile.get("repository")
            else None
        )
        builtin_cli = Path(sys.executable).parent / "wechat-mac-export"
        which_cli = shutil.which("wechat-mac-export")
        cli = next(
            (p for p in (repo_cli, builtin_cli, Path(which_cli) if which_cli else None) if p and p.is_file()),
            None,
        )
        source = Path(profile["live_source"]).expanduser()
        key = Path(profile["key_file"]).expanduser()
        if cli is None or not source.is_dir() or not key.is_file():
            raise ValueError("本地导出配置不完整")
        selected = chat.strip() if chat else None
        if selected:
            existing = _existing(store)
            matches = [r for r in existing.values() if selected in (r["id"], r["code"], r["label"])]
            if len(matches) > 1:
                raise ValueError("会话名重名，请传唯一 ID 或代号")
            if matches:
                selected = matches[0]["id"]
                chat_type = "group" if selected.endswith("@chatroom") else "private"
        root = Path(profile["work_root"]).expanduser()
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock_path = root / ".zhiyin-refresh.lock"
        if lock_path.is_symlink():
            raise ValueError("刷新锁不能是符号链接")
        with lock_path.open("a") as lock:
            lock_path.chmod(0o600)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"status": "busy", "scope": scope, "message": "已有刷新正在运行"}
            run_dir = Path(tempfile.mkdtemp(prefix="zhiyin-refresh-", dir=root))
            snapshot, output = run_dir / "snapshot", run_dir / "export"
            deadline = time.monotonic() + 180

            def run(step, *args):
                return subprocess.run(
                    [str(cli), step, *map(str, args)],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=max(1, deadline - time.monotonic()),
                )

            stage = "snapshot"
            run(stage, "--source", source, "--output", snapshot)
            stage = "verify"
            run(stage, "--snapshot", snapshot, "--key-file", key, "--handoff-dir", run_dir)
            stage = "export"
            args = [
                "--snapshot",
                snapshot,
                "--key-file",
                key,
                "--output",
                output,
                "--handoff-dir",
                run_dir,
            ]
            if all_chats:
                args += ["--include-groups"]
            else:
                args += ["--group" if chat_type == "group" else "--chat", selected]
            if include_images:
                args += ["--account-dir", source.parent]
                if images_since is not None:
                    args += ["--images-since", str(images_since)]
            exported = run(stage, *args)
            export_stats = json.loads(exported.stdout)
            stage = "import"
            entries = _preserve_metadata(store, output)
            if not entries:
                return {"status": "not_found", "scope": scope, "message": "快照中没有匹配会话"}
            stats = import_wechat(store, output)
            latest = None
            for entry in entries:
                with (output / entry["folder"] / "chat.jsonl").open(encoding="utf-8") as messages:
                    for line in messages:
                        if line.strip():
                            stamp = json.loads(line)["time"]
                            if latest is None or datetime.fromisoformat(
                                stamp
                            ) > datetime.fromisoformat(latest):
                                latest = stamp
            return {
                "status": "ok",
                "scope": scope,
                "exported_conversations": len(entries),
                "scanned": stats["scanned"],
                "inserted": stats["inserted"],
                "duplicates": stats["duplicates"],
                "excluded_contacts": stats["excluded_contacts"],
                "latest_message_time": latest,
                "refreshed_at": datetime.now(UTC).isoformat(),
                "images_since": images_since,
                "images_requested": include_images,
                "images": {
                    key: export_stats[key]
                    for key in (
                        "images_exported",
                        "images_missing",
                        "images_failed",
                        "images_full",
                        "images_high",
                        "images_thumbnail",
                    )
                    if type(export_stats.get(key)) is int
                },
                "message": "已更新本机索引；截止时间取决于本机已同步数据。原始知识目录未覆盖。",
            }
    except Exception:  # noqa: BLE001 -- never return exporter output, keys or chat text
        return {
            "status": "error",
            "scope": scope,
            "stage": stage,
            "message": "刷新未完成，请检查本地导出配置、权限及交接提示；未将失败阶段视为成功。",
        }
