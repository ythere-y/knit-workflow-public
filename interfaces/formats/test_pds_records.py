import struct
import unittest

from inspect_file import cxc_records
from test_cxc_v10 import fixture


class ArchiveRecords(unittest.TestCase):
    tag = bytes.fromhex("ff fe ff 03 43 00 58 00 43 00")

    def test_empty_then_embedded_v10(self):
        cxc = fixture()
        payload = self.tag + bytes(4) + self.tag + struct.pack("<I", len(cxc)) + cxc
        empty, embedded = cxc_records(payload)
        self.assertEqual(empty, {"offset_in_stream": 14, "bytes": 0})
        self.assertEqual(embedded["offset_in_stream"], 28)
        self.assertEqual(embedded["layout"]["start_needles"], 100)
        self.assertTrue(embedded["layout"]["byte_exact_roundtrip"])

    def test_truncated_length_or_payload(self):
        for suffix in (bytes(3), struct.pack("<I", 9) + b"ab"):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                cxc_records(self.tag + suffix)
