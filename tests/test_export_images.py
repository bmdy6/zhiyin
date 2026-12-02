import hashlib
import json
import sqlite3
import struct
import tempfile
import unittest
from pathlib import Path

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

from wechat_mac_export.images import decode_dat, derive_keys, export_images, wxgf_hevc
from wechat_mac_export.messages import collect_messages, write_export


class ImageTests(unittest.TestCase):
    def test_v2_preserves_exact_aes_boundary_and_raw_middle(self):
        key = b'0123456789abcdef'
        for size in (15, 16, 1024):
            original = b'\xff\xd8\xff' + b'a' * (size - 3) + b'middle' + b'tail\xff\xd9'
            tail = original[-6:]
            data = (b'\x07\x08V2\x08\x07' + struct.pack('<II', size, 6) + b'\0'
                    + AES.new(key, AES.MODE_ECB).encrypt(pad(original[:size], 16))
                    + original[size:-6] + bytes(x ^ 71 for x in tail))
            self.assertEqual(decode_dat(data, [(key, 71)]), original)
            with self.assertRaises(ValueError):
                decode_dat(data, [(b'x' * 16, 71)])
            with self.assertRaises(ValueError):
                decode_dat(data[:30], [(key, 71)])

    def test_legacy_xor_and_disk_key_derivation(self):
        original = b'\x89PNG\r\n\x1a\nhello'
        self.assertEqual(decode_dat(bytes(x ^ 83 for x in original), []), original)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'key_123456_1.statistic').touch()
            (root / 'key_0_1.statistic').touch()
            self.assertEqual(derive_keys(root, 'wxid_owner'),
                             [(hashlib.md5(b'123456wxid_owner').hexdigest()[:16].encode(), 64)])

    def test_wxgf_partition_bounds(self):
        hevc = b'\0\0\0\1\x40\x01payload'
        header = b'wxgf' + bytes([18, 0, 2]) + struct.pack('>HH', 32, 24) + bytes(7)
        data = header + struct.pack('>I', len(hevc)) + hevc
        self.assertEqual(wxgf_hevc(data), hevc)
        with self.assertRaises(ValueError):
            wxgf_hevc(data[:-2])

    def test_packed_attachment_id_and_deduplicated_links_for_groups(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cid, iid = 'class@chatroom', 'a' * 32
            db = sqlite3.connect(root / 'message_0.db')
            db.executescript('CREATE TABLE Name2Id(user_name); INSERT INTO Name2Id VALUES ("owner"),("member"),("class@chatroom");')
            table = 'Msg_' + hashlib.md5(cid.encode()).hexdigest()
            db.execute(f'CREATE TABLE {table}(local_id,server_id,create_time,local_type,real_sender_id,message_content,packed_info_data)')
            for lid in (1, 2):
                db.execute(f'INSERT INTO {table} VALUES (?,?,?,?,?,?,?)', (lid, lid, 1795930200, 3, 2, '<msg><img md5="' + 'b' * 32 + '"/></msg>', b'\x1a\x22\x22\x20' + iid.encode()))
            db.commit(); db.close()
            chats, unresolved = collect_messages(root, 'owner', None, include_groups=True)
            self.assertEqual(chats[cid][1][0]['image_id'], iid)
            account = root / 'account'
            folder = account / 'msg/attach' / hashlib.md5(cid.encode()).hexdigest() / '2026-11/Img'
            folder.mkdir(parents=True)
            photo = b'\xff\xd8\xffimage\xff\xd9'
            (folder / (iid + '.dat')).write_bytes(photo)
            out = root / 'out'; out.mkdir()
            stats = export_images(out, chats, account, [])
            self.assertEqual(stats['images_exported'], 2)
            self.assertEqual(len(list((out / 'media').glob('*.jpg'))), 1)
            write_export(out, chats, unresolved)
            entry = json.loads((out / '001/chat.jsonl').read_text().splitlines()[0])
            self.assertTrue((out / entry['image']['path']).is_file())
            self.assertIn('../media/', (out / '001/chat.md').read_text())

    def test_missing_and_symlinked_images_are_explicit(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); out = root / 'out'; out.mkdir()
            chats = {'peer': ('peer', [{'image_id': 'a'*32, 'timestamp': 1795930200, 'type': 3}])}
            stats = export_images(out, chats, root / 'account', [])
            self.assertEqual(stats['images_missing'], 1)
            self.assertEqual(chats['peer'][1][0]['image']['status'], 'missing')

    def test_quality_counts_distinguish_thumbnails_and_full_images(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); out = root / 'out'; out.mkdir()
            account = root / 'account'
            folder = account / 'msg/attach' / hashlib.md5(b'peer').hexdigest() / '2026-11/Img'
            folder.mkdir(parents=True)
            rows = [{'image_id': c * 32, 'timestamp': 1795930200, 'type': 3}
                    for c in 'abcd']
            for c, suffix in [('a', ''), ('b', '_h'), ('c', '_t')]:
                (folder / (c * 32 + suffix + '.dat')).write_bytes(b'\xff\xd8\xffimage\xff\xd9')
            # A failed high-quality candidate must count its successful fallback.
            (folder / ('c' * 32 + '_h.dat')).write_bytes(b'invalid')
            stats = export_images(out, {'peer': ('peer', rows)}, account, [])
            self.assertEqual(stats['images_exported'], 3)
            self.assertEqual(stats['images_full'], 1)
            self.assertEqual(stats['images_high'], 1)
            self.assertEqual(stats['images_thumbnail'], 1)
            self.assertEqual(stats['images_missing'], 1)
