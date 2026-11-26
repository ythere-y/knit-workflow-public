"""检查 PDS 中的常规 CFB 流或离线 CXC v10 工艺单。"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import struct

import cxc_v10


FREE, END, FAT_SECTOR, DIFAT_SECTOR = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD, 0xFFFFFFFC


def sha(data):
    return hashlib.sha256(data).hexdigest()


def audit_regular_cfb(data):
    if len(data) < 512:
        raise ValueError("CFB 头部不足 512 字节")
    if data[:8] != bytes.fromhex("d0cf11e0a1b11ae1"):
        raise ValueError("CFB magic不匹配")
    u16 = lambda offset: struct.unpack_from("<H", data, offset)[0]
    u32 = lambda offset: struct.unpack_from("<I", data, offset)[0]
    major, byte_order, shift, mini_shift = u16(26), u16(28), u16(30), u16(32)
    if (major, byte_order, shift, mini_shift) != (3, 0xFFFE, 9, 6):
        raise ValueError("独立审计只支持本次CFB v3/512/64布局")
    sector_size = 1 << shift
    if len(data) % sector_size:
        raise ValueError("文件未按512字节闭合")
    total = len(data) // sector_size - 1

    def sector(sid):
        if not 0 <= sid < total:
            raise ValueError(f"扇区越界：{sid}")
        return data[(sid + 1) * sector_size:(sid + 2) * sector_size]

    fat_ids = [x for x in struct.unpack_from("<109I", data, 76) if x != FREE]
    difat_ids, next_difat = [], u32(68)
    for _ in range(u32(72)):
        if next_difat in difat_ids:
            raise ValueError("DIFAT循环")
        difat_ids.append(next_difat)
        values = struct.unpack("<128I", sector(next_difat))
        fat_ids.extend(x for x in values[:-1] if x != FREE)
        next_difat = values[-1]
    if u32(72) and next_difat != END:
        raise ValueError("DIFAT尾部未结束")
    if len(fat_ids) != u32(44) or len(set(fat_ids)) != len(fat_ids):
        raise ValueError("FAT扇区数不匹配或重复")
    fat = [x for sid in fat_ids for x in struct.unpack("<128I", sector(sid))]
    if len(fat) < total:
        raise ValueError("FAT不足以覆盖文件扇区")
    if any(fat[sid] != FAT_SECTOR for sid in fat_ids):
        raise ValueError("FAT扇区标记不匹配")
    if any(fat[sid] != DIFAT_SECTOR for sid in difat_ids):
        raise ValueError("DIFAT扇区标记不匹配")

    def chain(first, length=None):
        result, seen = [], set()
        current = first
        while current != END:
            if not 0 <= current < total or current in seen:
                raise ValueError("链越界、保留值或循环")
            seen.add(current)
            result.append(current)
            current = fat[current]
        if length is not None and len(result) != math.ceil(length / sector_size):
            raise ValueError("链长度与声明流长度不匹配")
        return result

    owners = {}

    def claim(ids, owner):
        for sid in ids:
            if sid in owners:
                raise ValueError(f"扇区重复占用：{sid}, {owner}, {owners[sid]}")
            owners[sid] = owner

    claim(fat_ids, "FAT")
    claim(difat_ids, "DIFAT")
    directory_ids = chain(u32(48))
    claim(directory_ids, "directory")
    directory = b"".join(sector(sid) for sid in directory_ids)
    entries = []
    for sid, pos in enumerate(range(0, len(directory), 128)):
        raw = directory[pos:pos + 128]
        length, = struct.unpack_from("<H", raw, 64)
        typ = raw[66]
        if typ and (length < 2 or length > 64 or length % 2):
            raise ValueError("目录名长度无效")
        name = raw[:max(0, length - 2)].decode("utf-16-le") if typ else ""
        left, right, child = struct.unpack_from("<III", raw, 68)
        first, size = struct.unpack_from("<IQ", raw, 116)
        entries.append({"id": sid, "name": name, "type": typ, "left": left, "right": right,
                        "child": child, "first_sector": first, "bytes": size})
    if not entries:
        raise ValueError("CFB 目录为空")
    root = entries[0]
    if root["type"] != 5 or root["bytes"] or u32(64):
        raise ValueError("本审计要求root无mini-stream、MiniFAT数量0")
    visited = {0}
    paths = []

    def tree(sid, parent):
        if sid == FREE:
            return
        if sid in visited or not 0 <= sid < len(entries):
            raise ValueError("目录引用循环、重复或越界")
        visited.add(sid)
        entry = entries[sid]
        if entry["type"] not in (1, 2):
            raise ValueError("目录树引用无效项")
        tree(entry["left"], parent)
        path = parent + [entry["name"]]
        paths.append((path, entry))
        if entry["type"] == 1:
            tree(entry["child"], path)
        elif entry["child"] != FREE:
            raise ValueError("stream含非法子目录")
        tree(entry["right"], parent)

    tree(root["child"], [])
    active = {entry["id"] for entry in entries if entry["type"]}
    if visited != active:
        raise ValueError("目录存在不可达有效项")
    streams, stream_data = [], {}
    for path, entry in paths:
        if entry["type"] != 2:
            continue
        if 0 < entry["bytes"] < u32(56):
            raise ValueError("本次独立审计不支持mini-stream")
        ids = chain(entry["first_sector"], entry["bytes"])
        claim(ids, "/".join(path))
        payload = b"".join(sector(sid) for sid in ids)[:entry["bytes"]]
        streams.append({"path": path, "bytes": len(payload), "declared_bytes": entry["bytes"],
                        "sha256": sha(payload), "sector_count": len(ids), "sectors": ids})
        stream_data[tuple(path)] = payload
    unclaimed = [sid for sid in range(total) if fat[sid] != FREE and sid not in owners]
    if unclaimed:
        raise ValueError(f"存在未解释的已分配扇区：{unclaimed}")
    report = {"version": major, "sector_bytes": sector_size, "mini_sector_bytes": 1 << mini_shift,
              "total_sectors_excluding_header": total, "fat_sectors": fat_ids, "difat_sectors": difat_ids,
              "directory_sectors": directory_ids, "directory_entries": entries,
              "free_sector_count": sum(fat[sid] == FREE for sid in range(total)),
              "sector_claim_count": len(owners), "crosslinks": 0, "cycles": 0,
              "unclaimed_allocated_sectors": unclaimed, "streams": streams,
              "scope": "本文件常规CFB扇区/目录引用/流长度审计，不声明完整MS-CFB一致性或PDS业务正确性"}
    return report, stream_data


def summarize_cxc(data):
    image = cxc_v10.parse(data)
    return {
        "version": 10,
        "bytes": len(data),
        "start_needles": struct.unpack_from("<I", image.header)[0],
        "rows_per_group": [len(group) for group in image.groups],
        "extra_records": len(image.extra_records),
        "archive_bytes": [len(image.archive_first), len(image.archive_second)],
        "byte_exact_roundtrip": cxc_v10.encode(image) == data,
    }


def cxc_records(payload):
    token = bytes.fromhex("ff fe ff 03") + "CXC".encode("utf-16-le")
    records = []
    pos = 0
    while (start := payload.find(token, pos)) != -1:
        count_at = start + len(token)
        offset = count_at + 4
        if offset > len(payload):
            raise ValueError("嵌入 CXC 的长度字段不完整")
        length, = struct.unpack_from("<I", payload, count_at)
        end = offset + length
        if end > len(payload):
            raise ValueError("嵌入 CXC 声明的长度超过所在流")
        record = {"offset_in_stream": offset, "bytes": length}
        if length >= 4:
            record["marker"] = struct.unpack_from("<I", payload, offset)[0]
            if record["marker"] == 10:
                record["layout"] = summarize_cxc(payload[offset:end])
        records.append(record)
        pos = end
    return records


def inspect_pds(data):
    report, streams = audit_regular_cfb(data)
    summary = []
    for path, payload in streams.items():
        records = cxc_records(payload)
        summary.append({"stream": "/".join(path), "bytes": len(payload), "cxc": records})
    return {"cfb_version": report["version"], "sector_bytes": report["sector_bytes"], "streams": summary}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        data = args.file.read_bytes()
        suffix = args.file.suffix.lower()
        if suffix == ".pds":
            result = inspect_pds(data)
        elif suffix == ".cxc":
            result = summarize_cxc(data)
        else:
            raise ValueError("请选择 .pds 或 .cxc 文件")
    except (OSError, ValueError, struct.error, RecursionError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
