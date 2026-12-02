import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

from wechat_mac_export.cdn import (download_image, image_source, load_credentials,
                                    pack_fields, unpack_fields)
from wechat_mac_export.images import export_images
from wechat_mac_export.messages import write_export


def vi(n):
    out = bytearray()
    while n > 127:
        out.append((n & 127) | 128); n >>= 7
    return bytes(out) + bytes([n])


def proto(field, value):
    if isinstance(value, bytes):
        return vi(field * 8 + 2) + vi(len(value)) + value
    return vi(field * 8) + vi(value)


class CDNTests(unittest.TestCase):
    def test_cdn_download_requires_explicit_option_and_account(self):
        from wechat_mac_export.cli import _parser, _run
        args = _parser().parse_args(['export', '--snapshot', '/missing', '--key-file', '/missing',
                                     '--output', '/missing-output', '--download-images'])
        self.assertTrue(args.download_images)
        with self.assertRaisesRegex(ValueError, 'account-dir'):
            _run(args)

    def test_cache_credentials_and_bounded_parsers(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'cache'
            node = proto(1, 1) + proto(8, b'fixture-auth')
            dns = proto(1, 1) + proto(2, 12345) + proto(7, node)
            p.write_bytes(proto(1, proto(1, b'wifi_wired') + proto(7, dns)))
            result = load_credentials(p, 123)
            self.assertEqual(result['authkey'], b'fixture-auth')
            self.assertEqual(result['weixinnum'], 12345)
            self.assertEqual(unpack_fields(pack_fields({'n': 1, 'data': b'abc'})),
                             {'n': b'1', 'data': b'abc'})
            with self.assertRaises(ValueError):
                unpack_fields(b'\xff' * 8)
            p.write_bytes(p.read_bytes()[:-1])
            with self.assertRaises(ValueError):
                load_credentials(p, 123)

    def test_full_download_uses_contiguous_encrypted_ranges(self):
        key = b'0123456789abcdef'
        # WeChat's CDN JPEG representation can retain a trailer after EOI.
        plain = b'\xff\xd8\xff' + b'a' * 81 + b'\xff\xd9' + b'metadata' * 3
        encrypted = AES.new(key, AES.MODE_ECB).encrypt(pad(plain, 16))
        source = {'fileid': 'a' * 32, 'aeskey': key.hex(), 'filetype': 2,
                  'message_md5': hashlib.md5(plain).hexdigest()}
        starts = []

        def transport(body):
            q = unpack_fields(body); start = int(q['rangestart']); end = int(q['rangeend'])
            starts.append(start); data = encrypted[start:end + 1]
            return pack_fields({'retcode': 0, 'rangestart': start,
                                'rangeend': start + len(data) - 1,
                                'totalsize': len(encrypted), 'filedata': data})

        result, raw, info = download_image(source, {}, transport=transport, chunk_size=32)
        self.assertEqual(result, plain)
        self.assertEqual(raw, encrypted)
        self.assertEqual(starts, [0, 32, 64, 96])
        self.assertTrue(info['message_md5_match'])
        with self.assertRaisesRegex(ValueError, 'cdn-range'):
            download_image(source, {}, transport=lambda _: pack_fields(
                {'retcode': 0, 'rangestart': 1, 'rangeend': 16,
                 'totalsize': 16, 'filedata': b'a' * 16}))
        with self.assertRaisesRegex(ValueError, 'cdn-server'):
            download_image(source, {}, transport=lambda _: pack_fields({'retcode': -1}))

    def test_thumbnail_upgrade_keeps_sources_and_never_serializes_credentials(self):
        source = image_source('<msg><img aeskey="' + '01' * 16 +
                              '" cdnmidimgurl="' + 'a' * 32 + '" md5="' + 'b' * 32 + '"/></msg>')
        self.assertEqual(source['filetype'], 2)
        self.assertIsNone(image_source('<!DOCTYPE msg><msg/>'))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); account = root / 'account'; out = root / 'out'; out.mkdir()
            folder = account / 'msg/attach' / hashlib.md5(b'peer').hexdigest() / '2026-11/Img'
            folder.mkdir(parents=True)
            (folder / ('a' * 32 + '_t.dat')).write_bytes(b'\xff\xd8\xffthumb\xff\xd9')
            row = {'image_id': 'a' * 32, 'timestamp': 1795930200, 'type': 3,
                   'sender': 'them', 'text': '[图片]', '_image_source': source}
            chats = {'peer': ('peer', [row])}
            stats = export_images(out, chats, account, [], remote_fetch=lambda _: (
                b'\xff\xd8\xffcomplete\xff\xd9', b'encrypted-cdn-file', {'message_md5_match': False}))
            self.assertEqual(stats['images_full'], 1)
            self.assertEqual(stats['images_thumbnail'], 0)
            self.assertEqual(row['image']['download_quality'], 'mid')
            self.assertTrue((out / row['image']['source_path']).exists())
            write_export(out, chats, 0)
            payload = (out / '001/chat.jsonl').read_text()
            self.assertNotIn('aeskey', payload)
            self.assertNotIn('fileid', payload)
            self.assertNotIn('_image_source', payload)

    def test_remote_failure_preserves_thumbnail_and_exposes_pending_status(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); out = root / 'out'; out.mkdir()
            row = {'image_id': 'a' * 32, 'timestamp': 1795930200, 'type': 3,
                   '_image_source': {'fileid': 'fixture'}}
            def fail(_):
                raise ValueError('cdn-server-rejected')
            stats = export_images(out, {'peer': ('peer', [row])}, root / 'account', [], remote_fetch=fail)
            self.assertEqual(stats['images_missing'], 1)
            self.assertEqual(stats['images_download_failed'], 1)
            self.assertEqual(row['image']['full_image_error'], 'cdn-server-rejected')
