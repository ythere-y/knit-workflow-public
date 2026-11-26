"""第10版CXC格式层研究工具；仅在内存中解析/重建bytes。

依据固定版本的header/row机器指令确定长度与分组，不解释四平枚举、
转/针/次列或未知header保存字段。不提供文件写入或恒强控制。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import struct
from typing import Iterable


HEADER_BYTES = 0x260
ROW_BYTES = 0x80
EXTRA_BYTES = 0x20
COUNT_OFFSETS = (0x160, 0x164, 0x168, 0x16C, 0x170)  # 相对header，文件中须加4。


class LayoutError(ValueError):
    """数据未满足已确认的固定长度/边界条件。"""


@dataclass(frozen=True)
class Image:
    header: bytes
    groups: tuple[tuple[bytes, ...], ...]
    extra_records: tuple[bytes, ...]
    archive_first: bytes
    archive_second: bytes


def parse(data: bytes) -> Image:
    data = bytes(data)
    if len(data) < 4 + HEADER_BYTES:
        raise LayoutError("文件不足标记和608字节header")
    if struct.unpack_from("<I", data)[0] != 10:
        raise LayoutError("仅支持已调查的标记10")
    header = data[4 : 4 + HEADER_BYTES]
    counts = tuple(struct.unpack_from("<i", header, pos)[0] for pos in COUNT_OFFSETS)
    if any(count < 0 for count in counts):
        raise LayoutError("研究解析器不接受负计数")
    first_size = struct.unpack_from("<I", header, 0x174)[0]
    second_size = struct.unpack_from("<I", header, 0x18C)[0]
    expected = 4 + HEADER_BYTES + sum(counts[:4]) * ROW_BYTES + counts[4] * EXTRA_BYTES + first_size + second_size
    if expected != len(data):
        raise LayoutError(f"计数/归档长度未精确闭合文件：需要{expected}，实际{len(data)}")
    pos = 4 + HEADER_BYTES
    groups = []
    for count in counts[:4]:
        groups.append(tuple(data[pos + i * ROW_BYTES : pos + (i + 1) * ROW_BYTES] for i in range(count)))
        pos += count * ROW_BYTES
    extra = tuple(data[pos + i * EXTRA_BYTES : pos + (i + 1) * EXTRA_BYTES] for i in range(counts[4]))
    pos += counts[4] * EXTRA_BYTES
    first = data[pos : pos + first_size]
    pos += first_size
    second = data[pos : pos + second_size]
    return Image(header, tuple(groups), extra, first, second)


def _records(values: Iterable[bytes], size: int) -> tuple[bytes, ...]:
    result = tuple(bytes(value) for value in values)
    if len(result) > 0x7FFFFFFF or any(len(value) != size for value in result):
        raise LayoutError(f"记录必须逐条为{size}字节，数量须可表示为非负int32")
    return result


def encode(image: Image) -> bytes:
    if len(image.header) != HEADER_BYTES or len(image.groups) != 4:
        raise LayoutError("必须提供608字节header及完整四组记录")
    groups = tuple(_records(group, ROW_BYTES) for group in image.groups)
    extra = _records(image.extra_records, EXTRA_BYTES)
    if max(len(image.archive_first), len(image.archive_second)) > 0xFFFFFFFF:
        raise LayoutError("归档长度超出uint32")
    header = bytearray(image.header)
    for offset, count in zip(COUNT_OFFSETS, tuple(map(len, groups)) + (len(extra),)):
        struct.pack_into("<i", header, offset, count)
    struct.pack_into("<I", header, 0x174, len(image.archive_first))
    struct.pack_into("<I", header, 0x18C, len(image.archive_second))
    # 未知header字段（包括文件0xb8）保持输入原值；此处不声称计算校验值。
    return (struct.pack("<I", 10) + bytes(header) + b"".join(b"".join(group) for group in groups)
            + b"".join(extra) + image.archive_first + image.archive_second)


def rebuild_copy(source: bytes, *, groups: Iterable[Iterable[bytes]],
                 extra_records: Iterable[bytes], start_needles: int | None = None) -> bytes:
    """显式替换所有组，返回候选bytes；调用者负责未知组织/行语义。

    不能把返回值称作已被恒强接受的矩形或生产文件。归档与未知header保留。
    """
    image = parse(source)
    supplied = tuple(tuple(group) for group in groups)
    if len(supplied) != 4:
        raise LayoutError("必须显式指定全部四组，不隐式沿用旧领片行")
    header = bytearray(image.header)
    if start_needles is not None:
        if type(start_needles) is not int or not 0 < start_needles <= 0xFFFFFFFF:
            raise LayoutError("起始针数须为1..UINT32_MAX整数")
        struct.pack_into("<I", header, 0, start_needles)
    return encode(replace(image, header=bytes(header), groups=supplied, extra_records=tuple(extra_records)))
