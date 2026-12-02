"""Offline local image export. No CDN requests, process access, or key logging.

Format references: wuyuxiangX/wechat-export-macos (macos-4.1.md),
docs.rs/wechat-media (WXGF envelope); implementation uses existing PyCryptodome.
"""
from datetime import datetime, timezone, timedelta
import hashlib
from pathlib import Path
import re
import struct
import subprocess

from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

MAX_BYTES = 64 * 1024 * 1024
SIGNATURE = b'\x07\x08V2\x08\x07'


def image_extension(data: bytes) -> str | None:
    for prefix, ext in ((b'\xff\xd8\xff', 'jpg'), (b'\x89PNG\r\n\x1a\n', 'png'),
                        (b'GIF8', 'gif'), (b'wxgf', 'wxgf')):
        if data.startswith(prefix):
            return ext
    if data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        return 'webp'
    return None


def derive_keys(directory: Path, owner: str) -> list[tuple[bytes, int]]:
    codes = set()
    for path in directory.glob('key_*.statistic'):
        match = re.fullmatch(r'key_(\d+)_.*\.statistic', path.name)
        if match and int(match[1]):
            codes.add(int(match[1]))
    return [(hashlib.md5(f'{code}{owner}'.encode()).hexdigest()[:16].encode(), code & 255)
            for code in sorted(codes)]


def decode_dat(data: bytes, keys: list[tuple[bytes, int]]) -> bytes:
    if not data or len(data) > MAX_BYTES:
        raise ValueError('image-size-invalid')
    if image_extension(data):
        return data
    if data.startswith(SIGNATURE):
        if len(data) < 31:
            raise ValueError('image-header-truncated')
        size, tail = struct.unpack_from('<II', data, 6)
        # PKCS7 includes a full padding block when the plaintext is aligned.
        encrypted = (size // 16 + 1) * 16
        start, end = 15, 15 + encrypted
        if size == 0 or end + tail > len(data):
            raise ValueError('image-segments-invalid')
        for key, xor in keys:
            try:
                head = unpad(AES.new(key, AES.MODE_ECB).decrypt(data[start:end]), 16)
            except ValueError:
                continue
            if len(head) != size or not image_extension(head):
                continue
            middle_end = len(data) - tail
            result = head + data[end:middle_end] + bytes(b ^ xor for b in data[middle_end:])
            if result.startswith(b'\xff\xd8\xff') and not result.endswith(b'\xff\xd9'):
                continue
            return result
        raise ValueError('image-key-unavailable-or-invalid')
    for xor in range(256):
        if image_extension(bytes(b ^ xor for b in data[:16])):
            return bytes(b ^ xor for b in data)
    raise ValueError('image-format-unsupported')


def wxgf_hevc(data: bytes) -> bytes:
    if len(data) < 19 or not data.startswith(b'wxgf') or data[5:7] != b'\0\2':
        raise ValueError('wxgf-header-invalid')
    width, height = struct.unpack_from('>HH', data, 7)
    if not (0 < width <= 8192 and 0 < height <= 8192) or width * height > 32_000_000:
        raise ValueError('wxgf-dimensions-invalid')
    position, largest = data[4] + 4, b''
    while position + 6 <= len(data):
        code = 4 if data[position:position+4] == b'\0\0\0\1' else 3 if data[position:position+3] == b'\0\0\1' else 0
        if code:
            length = struct.unpack_from('>I', data, position-4)[0]
            kind = (data[position+code] >> 1) & 63
            if code + 2 <= length <= len(data)-position and kind in (32, 33, 34):
                if length > len(largest):
                    largest = data[position:position+length]
                position += length
                continue
        position += 1
    if not largest:
        raise ValueError('wxgf-partition-missing')
    return largest


def wxgf_png(data: bytes) -> bytes:
    try:
        result = subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-threads', '1',
                                 '-max_alloc', '67108864', '-f', 'hevc', '-i', 'pipe:0',
                                 '-frames:v', '1', '-threads', '1', '-f', 'image2pipe',
                                 '-vcodec', 'png', 'pipe:1'], input=wxgf_hevc(data),
                                capture_output=True, timeout=20, check=True)
    except FileNotFoundError:
        raise ValueError('wxgf-needs-ffmpeg') from None
    except (subprocess.SubprocessError, OSError):
        raise ValueError('wxgf-decode-failed') from None
    if not result.stdout.startswith(b'\x89PNG') or len(result.stdout) > MAX_BYTES:
        raise ValueError('wxgf-preview-invalid')
    return result.stdout


def _store(root: Path, data: bytes, extension: str) -> str:
    name = hashlib.sha256(data).hexdigest() + '.' + extension
    path = root / 'media' / name
    path.parent.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink():
        raise ValueError('image-output-symlink')
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError('image-output-conflict')
    else:
        with path.open('xb') as stream:
            stream.write(data)
        path.chmod(0o600)
    return 'media/' + name


def export_images(root: Path, chats: dict, account: Path, keys: list[tuple[bytes, int]], *, remote_fetch=None) -> dict:
    stats = dict(images_exported=0, images_missing=0, images_failed=0,
                 images_full=0, images_high=0, images_thumbnail=0)
    base = account.resolve()
    for cid, (_, rows) in chats.items():
        conversation_hash = hashlib.md5(cid.encode()).hexdigest()
        for row in rows:
            if row['type'] != 3:
                continue
            iid = row.get('image_id', '')
            row['image'] = {'status': 'missing'}
            if not re.fullmatch(r'[a-f0-9]{32}', iid):
                stats['images_missing'] += 1
                continue
            month = datetime.fromtimestamp(row['timestamp'], timezone(timedelta(hours=8))).strftime('%Y-%m')
            folder = account / 'msg/attach' / conversation_hash / month / 'Img'
            candidates = [(folder / (iid + suffix + '.dat'), variant)
                          for suffix, variant in (('_h', 'high'), ('', 'full'), ('_t', 'thumbnail'))]
            found = False
            errors = []
            for source, variant in candidates:
                if not source.is_file():
                    continue
                internal_parents = list(source.parents)[:len(source.relative_to(account).parts)-1]
                if source.is_symlink() or not source.resolve().is_relative_to(base) or any(p.is_symlink() for p in internal_parents):
                    errors.append('image-source-symlink'); continue
                found = True
                try:
                    if source.stat().st_size > MAX_BYTES:
                        raise ValueError('image-size-invalid')
                    encrypted = source.read_bytes()
                    original = decode_dat(encrypted, keys)
                    ext = image_extension(original)
                    original_path = _store(root, original, ext)
                    source_path = _store(root, encrypted, 'dat')
                    preview = wxgf_png(original) if ext == 'wxgf' else original
                    row['image'] = {'status': 'exported', 'variant': variant,
                                    'path': _store(root, preview, 'png' if ext == 'wxgf' else ext),
                                    'original_path': original_path, 'source_path': source_path,
                                    'source_sha256': hashlib.sha256(encrypted).hexdigest(),
                                    'original_sha256': hashlib.sha256(original).hexdigest()}
                    if errors:
                        row['image']['higher_quality_errors'] = errors
                    stats['images_exported'] += 1
                    stats['images_' + variant] += 1
                    break
                except (OSError, ValueError) as exc:
                    errors.append(str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
            else:
                status = 'failed' if found or errors else 'missing'
                row['image'] = {'status': status, **({'errors': errors} if errors else {})}
                stats['images_failed' if status == 'failed' else 'images_missing'] += 1
    download_failed = 0
    if remote_fetch is not None:
        for _, rows in chats.values():
            for row in rows:
                source = row.get('_image_source')
                old = row.get('image', {})
                if row['type'] != 3 or (old.get('status') == 'exported' and old.get('variant') != 'thumbnail'):
                    continue
                if not source:
                    old['full_image_error'] = 'cdn-image-source-unavailable'
                    download_failed += 1
                    continue
                try:
                    plain, encrypted, info = remote_fetch(source)
                    ext = image_extension(plain)
                    if ext is None:
                        raise ValueError('cdn-image-format-invalid')
                    preview = wxgf_png(plain) if ext == 'wxgf' else plain
                    original_path = _store(root, plain, ext)
                    row['image'] = dict(
                        status='exported', variant='high' if source['filetype'] == 1 else 'full',
                        download_quality='high' if source['filetype'] == 1 else 'mid',
                        origin='wechat-cdn', path=_store(root, preview, 'png' if ext == 'wxgf' else ext),
                        original_path=original_path, source_path=_store(root, encrypted, 'cdnenc'),
                        source_sha256=hashlib.sha256(encrypted).hexdigest(),
                        original_sha256=hashlib.sha256(plain).hexdigest(), **info)
                    if old.get('status') == 'exported':
                        row['image']['thumbnail_path'] = old['path']
                except (OSError, ValueError) as exc:
                    detail = str(exc)
                    old['full_image_error'] = detail if re.fullmatch(r'cdn-[a-z-]{1,80}', detail) else 'cdn-download-failed'
                    download_failed += 1
        stats = dict(images_exported=0, images_missing=0, images_failed=0,
                     images_full=0, images_high=0, images_thumbnail=0,
                     images_download_failed=download_failed)
        for _, rows in chats.values():
            for row in rows:
                if row['type'] != 3:
                    continue
                meta = row['image']; status = meta['status']
                stats['images_' + ('exported' if status == 'exported' else 'missing' if status == 'missing' else 'failed')] += 1
                if status == 'exported':
                    stats['images_' + meta['variant']] += 1
    return stats
