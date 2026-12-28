#!/usr/bin/env python3
"""重建启动器单文件包，使其加载打过补丁的 BouncyCastle 程序集。

启动器 AirsideLauncher.exe 中的 BouncyCastle.Cryptography.dll 以原始 Deflate
方式压缩存储。如果在压缩数据里按“未压缩文件偏移”直接改字节，实际加载的
程序集不会变化。本脚本会：

1. 解析启动器的单文件包头，找到 BouncyCastle 压缩条目；
2. 解压并校验原程序集；
3. 用补丁版程序集重新压缩；
4. 压缩后长度可能变化，因此重写包头里所有受影响条目的偏移，以及
   deps.json / runtimeconfig.json 的偏移；
5. 更新可执行文件单文件标记前的“包头偏移”；
6. 保留包头之后的原始尾部数据（例如 PE 证书表）不变。
"""

from __future__ import annotations

import argparse
import hashlib
import pathlib
import struct
import zlib

BUNDLE_MARKER = bytes.fromhex(
    "8b1202b96a612038727b930214d7a03213f5b9e6efae3318ee3b2dce24b36aae"
)


def read_length_prefixed_string(data: bytes, offset: int) -> tuple[str, int]:
    length = data[offset]
    offset += 1
    if length & 0x80:
        shift = 7
        length &= 0x7F
        while True:
            byte = data[offset]
            offset += 1
            length |= (byte & 0x7F) << shift
            if not (byte & 0x80):
                break
            shift += 7
    end = offset + length
    return data[offset:end].decode("utf-8"), end


def write_length_prefixed_string(text: str) -> bytes:
    raw = text.encode("utf-8")
    length = len(raw)
    if length < 0x80:
        prefix = bytes([length])
    else:
        parts = [(length & 0x7F) | 0x80]
        length >>= 7
        while length >= 0x80:
            parts.append((length & 0x7F) | 0x80)
            length >>= 7
        parts.append(length)
        prefix = bytes(parts)
    return prefix + raw


def parse_header(data: bytes, header_offset: int) -> dict:
    p = header_offset
    major, minor, count = struct.unpack_from("<IIi", data, p)
    p += 12
    bundle_id, p = read_length_prefixed_string(data, p)
    deps, deps_size, rtc, rtc_size, flags = struct.unpack_from("<QQQQQ", data, p)
    p += 40

    entries = []
    for _ in range(count):
        offset, size, compressed_size = struct.unpack_from("<QQQ", data, p)
        p += 24
        file_type = data[p]
        p += 1
        name, p = read_length_prefixed_string(data, p)
        entries.append(
            {
                "off": offset,
                "size": size,
                "cs": compressed_size,
                "type": file_type,
                "name": name,
            }
        )

    return {
        "major": major,
        "minor": minor,
        "count": count,
        "bundle_id": bundle_id,
        "deps": deps,
        "deps_size": deps_size,
        "rtc": rtc,
        "rtc_size": rtc_size,
        "flags": flags,
        "entries": entries,
        "end": p,
    }


def serialize_header(header: dict) -> bytes:
    output = bytearray()
    output += struct.pack("<IIi", header["major"], header["minor"], header["count"])
    output += write_length_prefixed_string(header["bundle_id"])
    output += struct.pack(
        "<QQQQQ",
        header["deps"],
        header["deps_size"],
        header["rtc"],
        header["rtc_size"],
        header["flags"],
    )
    for entry in header["entries"]:
        output += struct.pack("<QQQ", entry["off"], entry["size"], entry["cs"])
        output.append(entry["type"])
        output += write_length_prefixed_string(entry["name"])
    return bytes(output)


def main() -> int:
    parser = argparse.ArgumentParser(description="重建启动器单文件包中的 BouncyCastle")
    parser.add_argument("--input", required=True, help="原始 AirsideLauncher.exe")
    parser.add_argument("--patched-bc", required=True, help="补丁后的 BouncyCastle DLL")
    parser.add_argument("--output", required=True, help="补丁后的 AirsideLauncher.exe")
    parser.add_argument(
        "--expected-original",
        help="可选：从原始启动器解压出的 BouncyCastle，用于校验解压结果",
    )
    args = parser.parse_args()

    source_path = pathlib.Path(args.input)
    output_path = pathlib.Path(args.output)
    patched_bc = pathlib.Path(args.patched_bc).read_bytes()

    data = source_path.read_bytes()
    marker_index = data.find(BUNDLE_MARKER)
    if marker_index < 0:
        raise SystemExit("找不到单文件包标记")
    if data.find(BUNDLE_MARKER, marker_index + 1) >= 0:
        raise SystemExit("发现多个单文件包标记，拒绝处理")
    header_offset = struct.unpack_from("<Q", data, marker_index - 8)[0]

    header = parse_header(data, header_offset)
    header_raw = data[header_offset : header["end"]]
    if serialize_header(header) != header_raw:
        raise SystemExit("包头回读序列化不一致，拒绝改写")

    bc_entries = [
        entry
        for entry in header["entries"]
        if entry["name"].replace("\\", "/").endswith("BouncyCastle.Cryptography.dll")
    ]
    if len(bc_entries) != 1:
        raise SystemExit(f"BouncyCastle 条目数量异常：{len(bc_entries)}")
    entry = bc_entries[0]
    if entry["cs"] == 0:
        raise SystemExit("BouncyCastle 条目未压缩，与启动器格式不符")

    old_raw = data[entry["off"] : entry["off"] + entry["cs"]]
    try:
        old_bc = zlib.decompress(old_raw, -15)
    except zlib.error as exc:
        raise SystemExit(f"解压原始 BouncyCastle 失败：{exc}") from exc
    if len(old_bc) != entry["size"]:
        raise SystemExit(
            f"原始 BouncyCastle 解压长度不符：{len(old_bc)} != {entry['size']}"
        )
    if args.expected_original:
        expected = pathlib.Path(args.expected_original).read_bytes()
        if old_bc != expected:
            raise SystemExit("原始启动器解压出的 BouncyCastle 与 --expected-original 不一致")
    if len(patched_bc) != entry["size"]:
        raise SystemExit(
            f"补丁版 BouncyCastle 大小不符：{len(patched_bc)} != {entry['size']}"
        )

    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    new_raw = compressor.compress(patched_bc) + compressor.flush()
    if zlib.decompress(new_raw, -15) != patched_bc:
        raise SystemExit("重新压缩后的数据回读失败")

    old_offset = entry["off"]
    old_end = old_offset + len(old_raw)
    delta = len(new_raw) - len(old_raw)

    # 压缩后长度变化会移动其后的全部内容，因此同步更新包头里的偏移。
    for item in header["entries"]:
        if item["off"] >= old_end:
            item["off"] += delta
    if header["deps"] >= old_end:
        header["deps"] += delta
    if header["rtc"] >= old_end:
        header["rtc"] += delta
    entry["cs"] = len(new_raw)

    new_header = serialize_header(header)
    if len(new_header) != len(header_raw):
        raise SystemExit("新包头长度发生变化，拒绝处理")

    new_header_offset = header_offset + delta
    tail = data[header["end"] :]
    output = bytearray()
    output += data[:old_offset]
    output += new_raw
    output += data[old_end:header_offset]
    output += new_header
    output += tail
    if len(output) != len(data) + delta:
        raise SystemExit("输出文件长度异常")

    struct.pack_into("<Q", output, marker_index - 8, new_header_offset)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(bytes(output))

    # 回读验证：包头可解析、偏移正确、BouncyCastle 内容一致。
    verify = output_path.read_bytes()
    verify_marker = verify.find(BUNDLE_MARKER)
    verify_header_offset = struct.unpack_from("<Q", verify, verify_marker - 8)[0]
    verify_header = parse_header(verify, verify_header_offset)
    verify_entry = next(
        item
        for item in verify_header["entries"]
        if item["name"].replace("\\", "/").endswith("BouncyCastle.Cryptography.dll")
    )
    verify_bc = zlib.decompress(
        verify[verify_entry["off"] : verify_entry["off"] + verify_entry["cs"]], -15
    )
    if verify_bc != patched_bc:
        raise SystemExit("回读校验失败：BouncyCastle 内容不一致")

    print(f"原始压缩大小：{len(old_raw)}，新压缩大小：{len(new_raw)}，差值：{delta:+d}")
    print(f"已生成补丁版启动器：{output_path}")
    print(f"SHA256：{hashlib.sha256(verify).hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
