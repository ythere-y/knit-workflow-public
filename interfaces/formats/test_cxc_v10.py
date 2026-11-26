"""格式层测试仅使用人工合成数据，不证明恒强接受或工艺正确。"""

import struct
import unittest

import cxc_v10


def fixture():
    header = bytearray(608)
    # 无关字段用于检查未知内容原样保留。
    header[0xB4:0xB8] = b"keep"
    struct.pack_into("<I", header, 0, 100)
    for offset, value in zip((0x160, 0x164, 0x168, 0x16C, 0x170), (2, 1, 0, 1, 2)):
        struct.pack_into("<i", header, offset, value)
    first, second = b"opaque-first", b"opaque-second"
    struct.pack_into("<I", header, 0x174, len(first))
    struct.pack_into("<i", header, 0x188, 1)
    struct.pack_into("<I", header, 0x18C, len(second))
    rows = (b"A" * 128 + b"B" * 128, b"C" * 128, b"", b"D" * 128)
    return struct.pack("<I", 10) + header + b"".join(rows) + b"E" * 32 + b"F" * 32 + first + second


class CxcV10Tests(unittest.TestCase):
    def test_parse_preserves_unknown_header_rows_archives_and_exact_eof(self):
        data = fixture()
        image = cxc_v10.parse(data)
        self.assertEqual(tuple(map(len, image.groups)), (2, 1, 0, 1))
        self.assertEqual(image.groups[0][1], b"B" * 128)
        self.assertEqual(image.extra_records, (b"E" * 32, b"F" * 32))
        self.assertEqual(image.archive_first, b"opaque-first")
        self.assertEqual(image.archive_second, b"opaque-second")
        self.assertEqual(cxc_v10.encode(image), data)

    def test_explicit_single_raw_row_replacement_removes_old_groups_without_mutating_input(self):
        data = fixture()
        before = bytes(data)
        row = bytes(range(128))
        candidate = cxc_v10.rebuild_copy(data, groups=((row,), (), (), ()), extra_records=(), start_needles=40)
        result = cxc_v10.parse(candidate)
        self.assertEqual(result.groups, ((row,), (), (), ()))
        self.assertEqual(result.extra_records, ())
        self.assertEqual(struct.unpack_from("<I", result.header, 0)[0], 40)
        self.assertEqual(result.header[0xB4:0xB8], b"keep")
        self.assertEqual(result.archive_first, b"opaque-first")
        self.assertEqual(result.archive_second, b"opaque-second")
        self.assertEqual(len(candidate), 4 + 608 + 128 + len(b"opaque-firstopaque-second"))
        self.assertEqual(data, before)

    def test_rejects_wrong_marker_truncation_negative_count_and_unaccounted_tail(self):
        data = fixture()
        negative = bytearray(data)
        struct.pack_into("<i", negative, 4 + 0x160, -1)
        excessive = bytearray(data)
        struct.pack_into("<i", excessive, 4 + 0x160, 0x7FFFFFFF)
        for value in (b"", data[:100], b"\x08\0\0\0" + data[4:], data[:-1], data + b"extra", bytes(negative), bytes(excessive)):
            with self.subTest(size=len(value)):
                with self.assertRaises(cxc_v10.LayoutError):
                    cxc_v10.parse(value)

    def test_rejects_partial_rows_missing_groups_and_out_of_range_needles(self):
        data = fixture()
        for groups, extra, needles in ((((b"x" * 127,), (), (), ()), (), 40),
                                      (((b"x" * 128,), (), ()), (), 40),
                                      (((b"x" * 128,), (), (), ()), (b"x" * 31,), 40),
                                      (((b"x" * 128,), (), (), ()), (), 0),
                                      (((b"x" * 128,), (), (), ()), (), 2**32)):
            with self.assertRaises(cxc_v10.LayoutError):
                cxc_v10.rebuild_copy(data, groups=groups, extra_records=extra, start_needles=needles)


if __name__ == "__main__":
    unittest.main()
