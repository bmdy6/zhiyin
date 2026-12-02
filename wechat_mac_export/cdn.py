"""Opt-in downloads from WeChat's own CDN using the local CDN configuration.

Wire format reference: wechaty/wechaty-puppet-padpro cdn-data-packer.ts
and cdn-manager.ts (Apache-2.0). No third-party service receives credentials.
"""
import hashlib
from pathlib import Path
import re
import struct
import subprocess
from xml.etree import ElementTree

from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

MAX_BYTES = 64 * 1024 * 1024
CDN_URL = 'https://c2c.cdn.weixin.qq.com/download'


def _varint(data, offset):
    value = 0
    for shift in range(0, 70, 7):
        if offset >= len(data):
            raise ValueError('cdn-cache-truncated')
        byte = data[offset]; offset += 1
        value |= (byte & 127) << shift
        if not byte & 128:
            return value, offset
    raise ValueError('cdn-cache-varint')


def _proto(data):
    offset = 0; result = []
    while offset < len(data):
        tag, offset = _varint(data, offset)
        field, wire = tag >> 3, tag & 7
        if not field:
            raise ValueError('cdn-cache-field')
        if wire == 0:
            value, offset = _varint(data, offset)
        elif wire in (1, 2, 5):
            if wire == 2:
                size, offset = _varint(data, offset)
            else:
                size = 8 if wire == 1 else 4
            if size > len(data) - offset:
                raise ValueError('cdn-cache-truncated')
            value = data[offset:offset + size]; offset += size
        else:
            raise ValueError('cdn-cache-wire')
        result.append((field, value))
    return result


def load_credentials(path: Path, client_version: int) -> dict:
    if path.is_symlink() or path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError('cdn-cache-invalid')
    entries = _proto(path.read_bytes())
    for number, network in entries:
        if number != 1 or not isinstance(network, bytes):
            continue
        for field, dns in _proto(network):
            if field != 7 or not isinstance(dns, bytes):
                continue
            values = _proto(dns)
            version = next((v for f, v in values if f == 1), None)
            uin = next((v for f, v in values if f == 2), None)
            for f, node in values:
                if f != 7 or not isinstance(node, bytes):
                    continue
                node = _proto(node)
                region = next((v for f, v in node if f == 1), None)
                auth = next((v for f, v in node if f == 8), None)
                if region == 1 and isinstance(auth, bytes) and 8 <= len(auth) <= 4096 and isinstance(uin, int):
                    return dict(ver=version, weixinnum=uin, authkey=auth,
                                clientversion=client_version)
    raise ValueError('cdn-cache-credentials-unavailable')


def image_source(xml: str) -> dict | None:
    if len(xml) > 1024 * 1024 or '<!DOCTYPE' in xml or '<!ENTITY' in xml:
        return None
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        return None
    img = root if root.tag == 'img' else root.find('.//img')
    if img is None:
        return None
    a = img.attrib
    if not re.fullmatch(r'[a-fA-F0-9]{32}', a.get('aeskey', '')):
        return None
    for name, kind in [('cdnbigimgurl', 1), ('cdnmidimgurl', 2)]:
        fileid = a.get(name, '')
        if re.fullmatch(r'[a-fA-F0-9]{16,8192}', fileid):
            return dict(fileid=fileid, aeskey=a['aeskey'], filetype=kind,
                        message_md5=a.get('md5', ''))
    return None


def pack_fields(values: dict) -> bytes:
    result = bytearray()
    for key, value in values.items():
        for item in (key.encode(), value if isinstance(value, bytes) else str(value).encode()):
            result.extend(struct.pack('>I', len(item))); result.extend(item)
    return bytes(result)


def unpack_fields(data: bytes) -> dict:
    if len(data) > MAX_BYTES + 65536:
        raise ValueError('cdn-response-size')
    result = {}; offset = 0
    while offset < len(data):
        pair = []
        for _ in range(2):
            if len(data) - offset < 4:
                raise ValueError('cdn-response-truncated')
            size = struct.unpack_from('>I', data, offset)[0]; offset += 4
            if size > len(data) - offset:
                raise ValueError('cdn-response-truncated')
            pair.append(data[offset:offset + size]); offset += size
        try:
            key = pair[0].decode('ascii')
        except UnicodeError:
            raise ValueError('cdn-response-key') from None
        if not key or len(key) > 128 or key in result:
            raise ValueError('cdn-response-key')
        result[key] = pair[1]
    return result


def _transport(body: bytes) -> bytes:
    # Fixed HTTPS origin, verified TLS, no redirect, and secrets only on stdin.
    try:
        result = subprocess.run([
            'curl', '--fail', '--silent', '--show-error', '--proto', '=https',
            '--connect-timeout', '10', '--max-time', '30', '--max-redirs', '0',
            '--max-filesize', str(MAX_BYTES + 65536),
            '-H', 'User-Agent: MicroMessenger Client',
            '-H', 'Content-Type: application/octet-stream',
            '--data-binary', '@-', CDN_URL], input=body, capture_output=True,
            check=True, timeout=35)
    except (OSError, subprocess.SubprocessError):
        raise ValueError('cdn-transport-failed') from None
    return result.stdout


def download_image(source: dict, credentials: dict, *, transport=None,
                   chunk_size: int = 1024 * 1024) -> tuple[bytes, bytes, dict]:
    transport = transport or _transport
    if not 16 <= chunk_size <= 4 * 1024 * 1024:
        raise ValueError('cdn-chunk-size')
    try:
        key = bytes.fromhex(source['aeskey'])
    except (KeyError, TypeError, ValueError):
        raise ValueError('cdn-image-key-invalid') from None
    if len(key) != 16 or source.get('filetype') not in (1, 2):
        raise ValueError('cdn-image-source-invalid')
    encrypted = bytearray(); total = None; count = 0
    while total is None or len(encrypted) < total:
        start = len(encrypted)
        request = dict(credentials, seq=count + 1, clientostype='Mac OS', nettype=1,
                       acceptdupack=1, safeproto=1, filetype=source['filetype'],
                       wxchattype=0, fileid=source['fileid'], lastretcode=0, ipseq=0,
                       wxmsgflag=b'', wxautostart=0, downpicformat=1, largesvideo=0,
                       sourceflag=0, rangestart=start, rangeend=start + chunk_size - 1)
        response = unpack_fields(transport(pack_fields(request)))
        if response.get('retcode') != b'0':
            raise ValueError('cdn-server-rejected')
        try:
            size = int(response['totalsize']); offset = int(response['rangestart'])
            end = int(response['rangeend']); block = response['filedata']
        except (KeyError, ValueError):
            raise ValueError('cdn-range-invalid') from None
        if (not 0 < size <= MAX_BYTES or (total is not None and size != total)
                or offset != start or not block or len(block) > chunk_size
                or end != start + len(block) - 1 or start + len(block) > size):
            raise ValueError('cdn-range-invalid')
        total = size; encrypted.extend(block); count += 1
    try:
        plain = unpad(AES.new(key, AES.MODE_ECB).decrypt(bytes(encrypted)), 16)
    except ValueError:
        raise ValueError('cdn-image-decrypt-failed') from None
    from .images import image_extension
    ext = image_extension(plain)
    # JPEG permits trailing application bytes after EOI. Preserve them rather
    # than rejecting or trimming WeChat's complete CDN representation.
    if not ext or (ext == 'jpg' and b'\xff\xd9' not in plain):
        raise ValueError('cdn-image-format-invalid')
    # The CDN can transcode HEVC/WXGF to JPEG: XML MD5 may describe that other
    # representation. Record the mismatch rather than claiming byte identity.
    return plain, bytes(encrypted), dict(
        message_md5_match=hashlib.md5(plain).hexdigest() == source.get('message_md5'),
        encrypted_bytes=len(encrypted), chunks=count, server_representation=ext)
