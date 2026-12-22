"""Command-line entry points for snapshot, verification, export, and handoff."""
import argparse
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory

import zstandard

from .cipher import DatabaseError, decrypt_database, verify_database
from .messages import collect_messages, connect, write_export
from .images import derive_keys, export_images
from .snapshot import create_snapshot, databases, verify_snapshot

CONTAINER = Path.home() / 'Library/Containers/com.tencent.xinWeChat'
HANDOFF = {
    'user': ('需要用户.txt', '请准备自己的加密数据库副本和已授权的配套密钥文件。密钥通过本地文件传入。\n'),
    'scan': ('需要扫码.txt', '若官方微信界面要求扫码，请本人核对设备后在官方客户端完成验证。回到终端后手动继续离线步骤。\n'),
}


def _outside_live(path: Path) -> Path:
    path = path.expanduser().resolve()
    if path.is_relative_to(CONTAINER.resolve()):
        raise ValueError('此路径需要在微信容器之外')
    return path


def _new_output(path: Path) -> Path:
    if path.expanduser().is_symlink():
        raise ValueError('目标不能是符号链接')
    path = _outside_live(path)
    if path.exists():
        raise ValueError('目标目录已存在')
    return path


def _master(path: Path) -> bytes:
    try:
        with path.expanduser().open('rb') as stream:
            data = stream.read(257)
    except OSError as exc:
        raise DatabaseError('密钥文件不存在或不可读，请检查文件路径及权限') from exc
    if len(data) == 32:
        return data
    if re.fullmatch(rb'[a-fA-F0-9]{64}', data.strip()):
        return bytes.fromhex(data.strip().decode('ascii'))
    raise DatabaseError('密钥文件应为 32 字节二进制或 64 位十六进制文本')


def _notice(directory: Path, action: str) -> None:
    directory = _outside_live(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    name, message = HANDOFF[action]
    try:
        with (directory / name).open('x', encoding='utf-8') as stream:
            stream.write(message)
    except FileExistsError:
        pass


def _verify_sources(root: Path, key: bytes, selected: list[Path]) -> None:
    for rel in selected:
        try:
            verify_database(root / rel, key)
        except DatabaseError as exc:
            raise DatabaseError(f'{rel.name}：{exc}') from exc


def _export(root: Path, key: bytes, selected: list[Path], owner: str | None, folder: str, output: Path, *, include_groups=False, group_selectors=(), account_dir=None, kvcomm_dir=None, chat=None, since=None, images_since=None, until=None, download_images=False, cdn_cache=None, cdn_client_version=0xf264210c) -> dict:
    if output.is_relative_to(root) or root.is_relative_to(output):
        raise ValueError('导出目录和快照必须独立')
    with TemporaryDirectory(dir=output.parent, prefix='.export-') as directory:
        temp = Path(directory)
        plain = temp / 'plain'
        plain.mkdir(mode=0o700)
        frames = 0
        for rel in selected:
            dest = plain / rel.name
            try:
                frames += decrypt_database(root / rel, key, dest)
            except DatabaseError as exc:
                raise DatabaseError(f'{rel.name}：{exc}') from exc
            with connect(dest) as conn:
                if conn.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                    raise DatabaseError(f'{rel.name}：SQLite quick_check 未通过')
        contact = plain / 'contact.db'
        chats, unresolved = collect_messages(plain, owner, contact if contact.is_file() else None, account_folder=folder, include_groups=include_groups, group_selectors=group_selectors, image_sources=download_images)
        if chat:
            matches = {cid for cid, (label, _) in chats.items() if cid == chat or label == chat}
            if len(matches) != 1:
                raise ValueError('会话未唯一匹配，请使用准确会话 ID')
            chats = {cid: item for cid, item in chats.items() if cid in matches}
        chats = {cid: (label, [r for r in rows if (since is None or r['timestamp'] >= since) and (until is None or r['timestamp'] <= until)])
                 for cid, (label, rows) in chats.items()}
        chats = {cid: item for cid, item in chats.items() if item[1]}
        verify_snapshot(root)
        stage = temp / 'export'
        stage.mkdir(mode=0o700)
        image_stats = {}
        if account_dir:
            if account_dir.name != folder:
                raise ValueError('图片账号目录与数据库快照账号不一致')
            if owner is None:
                with connect(plain / selected[0].name) as conn:
                    candidates = {r[0] for r in conn.execute('SELECT user_name FROM Name2Id')
                                  if folder == r[0] or folder.startswith(r[0] + '_')}
                if len(candidates) != 1:
                    raise ValueError('图片导出无法唯一识别本人账号')
                owner = candidates.pop()
            keys = derive_keys(kvcomm_dir or CONTAINER / 'Data/Documents/app_data/net/kvcomm', owner)
            remote_fetch = None
            if download_images:
                from .cdn import download_image, load_credentials
                credentials = load_credentials(cdn_cache or CONTAINER / 'Data/Documents/app_data/net/cdncomm/cdninfo_new.cache', cdn_client_version)
                remote_fetch = lambda source: download_image(source, credentials)
            media_chats = chats
            if images_since is not None:
                media_chats = {
                    cid: (label, [row for row in rows if row['timestamp'] >= images_since])
                    for cid, (label, rows) in chats.items()
                }
            image_stats = export_images(stage, media_chats, account_dir, keys, remote_fetch=remote_fetch)
        result = write_export(stage, chats, unresolved)
        if image_stats:
            with (stage / '统计.md').open('a', encoding='utf-8') as stream:
                stream.write('\n图片：' + json.dumps(image_stats, ensure_ascii=False) + '\n')
        if output.exists() or output.is_symlink():
            raise ValueError('导出目标已存在')
        stage.rename(output)
        return {**result, **image_stats, 'verified_databases': len(selected), 'committed_wal_frames': frames}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='使用已有密钥离线导出 macOS 微信 4.2.0 数据库副本')
    commands = parser.add_subparsers(dest='command', required=True)
    snapshot = commands.add_parser('snapshot', help='复制消息库、元数据及 WAL 文件')
    snapshot.add_argument('--source', required=True, type=Path, help='某一个账号的 db_storage 目录')
    snapshot.add_argument('--output', required=True, type=Path, help='新建的加密快照目录')
    for action, help_text in [('verify', '检查快照与所有数据库首页 HMAC'), ('export', '导出私聊和统计')]:
        command = commands.add_parser(action, help=help_text)
        command.add_argument('--snapshot', required=True, type=Path, help='snapshot 命令生成的目录')
        command.add_argument('--key-file', required=True, type=Path, help='配套的已有本地密钥文件')
        command.add_argument('--handoff-dir', type=Path, help='密钥不可用时写入需要用户.txt')
        if action == 'export':
            command.add_argument('--output', required=True, type=Path, help='新建的导出目录')
            command.add_argument('--include-groups', action='store_true', help='包含群聊；默认仅私聊')
            command.add_argument('--group', action='append', default=[], help='只导出指定群名或群 ID，可重复；重名须使用 ID')
            command.add_argument('--self-id', help='无法从账户目录识别时指定微信数据库中的本人账号标识')
            command.add_argument('--account-dir', type=Path, help='导出图片：配套 xwechat_files/<账号> 目录，只读')
            command.add_argument('--kvcomm-dir', type=Path, help='图片密钥派生所用 kvcomm 目录，默认当前微信容器')
            command.add_argument('--chat', help='只导出准确会话名或 ID（群聊仍须 --include-groups 或 --group）')
            command.add_argument('--images-since', type=int, help='只处理指定 Unix 秒及之后的图片，保留文字及行号')
            command.add_argument('--since', type=int, help='包含边界的起始 Unix 秒')
            command.add_argument('--until', type=int, help='包含边界的结束 Unix 秒')
            command.add_argument('--download-images', action='store_true', help='联网从微信CDN补取本机缺少的完整图片；需要 --account-dir')
            command.add_argument('--cdn-cache', type=Path, help='配套的本地 cdninfo_new.cache，默认当前微信容器；不输出授权参数')
            command.add_argument('--cdn-client-version', type=lambda value: int(value, 0), default=0xf264210c, help='CDN客户端协议版本，默认已验证的macOS微信4.2.1')
    handoff = commands.add_parser('handoff', help='写入人工接力提示文件')
    handoff.add_argument('--directory', required=True, type=Path)
    handoff.add_argument('--action', required=True, choices=tuple(HANDOFF))
    return parser


def _run(args) -> dict:
    if args.command == 'handoff':
        _notice(args.directory, args.action)
        return {'notice': HANDOFF[args.action][0]}
    if args.command == 'snapshot':
        source = args.source.expanduser().resolve(strict=True)
        return {'snapshot_files': create_snapshot(source, _new_output(args.output))}
    if args.command == 'export' and args.download_images and args.account_dir is None:
        raise ValueError('--download-images 需要 --account-dir')
    root = _outside_live(args.snapshot)
    metadata = verify_snapshot(root)
    selected = databases(root)
    try:
        key = _master(args.key_file)
        _verify_sources(root, key, selected)
    except (DatabaseError, OSError):
        if args.handoff_dir is not None:
            _notice(args.handoff_dir, 'user')
        raise
    if args.command == 'verify':
        return {'verified_databases': len(selected)}
    if args.since is not None and args.until is not None and args.since > args.until:
        raise ValueError('起始时间不能晚于结束时间')
    return _export(root, key, selected, args.self_id, metadata.get('account_folder', ''), _new_output(args.output), include_groups=args.include_groups, group_selectors=tuple(args.group), account_dir=args.account_dir.expanduser().resolve(strict=True) if args.account_dir else None, kvcomm_dir=args.kvcomm_dir, chat=args.chat, since=args.since, images_since=args.images_since, until=args.until, download_images=args.download_images, cdn_cache=args.cdn_cache, cdn_client_version=args.cdn_client_version)


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)
    args = _parser().parse_args(argv)
    try:
        print(json.dumps(_run(args), ensure_ascii=False))
        return 0
    except (ValueError, OSError, sqlite3.Error, zstandard.ZstdError) as exc:
        if isinstance(exc, (OSError, sqlite3.Error, zstandard.ZstdError, json.JSONDecodeError)):
            detail = type(exc).__name__
        else:
            detail = str(exc)
        print(f'操作停止（{detail}）', file=sys.stderr)
        return 1
