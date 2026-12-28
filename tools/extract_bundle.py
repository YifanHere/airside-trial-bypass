#!/usr/bin/env python3
"""从 .NET 单文件应用程序中解析并提取捆绑文件。

Airside 的两个可执行文件使用 .NET 单文件包（格式版本 6.0）。可执行文件内
有一个固定的 32 字节标记，标记前 8 字节保存包头在文件中的绝对偏移。包头
记录了依赖清单、运行时配置，以及每个捆绑文件的偏移、大小、压缩大小和名称。

用法：
    python extract_bundle.py Airside.exe extracted_sim
    python extract_bundle.py AirsideLauncher.exe extracted_launcher \
        --only BouncyCastle.Cryptography.dll
"""

from __future__ import annotations

import argparse
import json
import pathlib
import struct
import sys
import zlib

# .NET 单文件包固定标记，位于宿主程序内部
BUNDLE_MARKER = bytes.fromhex(
    "8b1202b96a612038727b930214d7a03213f5b9e6efae3318ee3b2dce24b36aae"
)


def read_length_prefixed_string(data: bytes, offset: int) -> tuple[str, int]:
    """读取 .NET 单文件包使用的“压缩长度前缀 + UTF-8 字符串”。"""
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
    if end > len(data):
        raise ValueError("包内字符串越界")
    return data[offset:end].decode("utf-8"), end


def parse_header(data: bytes, header_offset: int) -> dict:
    """解析单文件包头。"""
    p = header_offset
    major, minor, count = struct.unpack_from("<IIi", data, p)
    p += 12
    bundle_id, p = read_length_prefixed_string(data, p)
    deps_offset, deps_size, rtc_offset, rtc_size, flags = struct.unpack_from(
        "<QQQQQ", data, p
    )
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
        "deps": deps_offset,
        "deps_size": deps_size,
        "runtime_config": rtc_offset,
        "runtime_config_size": rtc_size,
        "flags": flags,
        "entries": entries,
        "header_end": p,
    }


def load_bundle(data: bytes) -> dict:
    """定位标记、读取包头，并返回带内部字段的清单。"""
    marker_index = data.find(BUNDLE_MARKER)
    if marker_index < 0:
        raise ValueError("找不到 .NET 单文件包标记")
    if marker_index < 8:
        raise ValueError("单文件包标记位置异常")
    header_offset = struct.unpack_from("<Q", data, marker_index - 8)[0]
    if not 0 <= header_offset < len(data):
        raise ValueError(f"包头偏移非法：{header_offset:#x}")
    manifest = parse_header(data, header_offset)
    manifest["_header_offset"] = header_offset
    manifest["_marker_index"] = marker_index
    return manifest


def should_extract(name: str, only: list[str] | None) -> bool:
    """判断某个条目是否需要提取。"""
    normalized = name.replace("\\", "/")
    if not only:
        return True
    for item in only:
        item = item.replace("\\", "/")
        if "/" in item:
            if normalized.endswith(item):
                return True
        elif normalized.rsplit("/", 1)[-1] == item:
            return True
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="提取 Airside 单文件包中的程序集/资源")
    parser.add_argument("bundle", help="单文件可执行文件路径，例如 Airside.exe")
    parser.add_argument("out_dir", help="输出目录")
    parser.add_argument(
        "--only",
        action="append",
        metavar="名称",
        help="只提取指定名称（可重复），例如 BouncyCastle.Cryptography.dll",
    )
    args = parser.parse_args()

    bundle_path = pathlib.Path(args.bundle)
    out_dir = pathlib.Path(args.out_dir)
    data = bundle_path.read_bytes()
    manifest = load_bundle(data)

    if manifest["major"] != 6 or manifest["minor"] != 0:
        print(
            f"警告：包格式版本为 {manifest['major']}.{manifest['minor']}，"
            "本工具按 6.0 格式解析。",
            file=sys.stderr,
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_to_save = {
        key: value for key, value in manifest.items() if not key.startswith("_")
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest_to_save, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )

    files_dir = out_dir / "files"
    extracted = 0
    for entry in manifest["entries"]:
        if not should_extract(entry["name"], args.only):
            continue

        # 压缩条目的 cs 是压缩后的真实长度；未压缩条目的 cs 为 0。
        stored_size = entry["cs"] or entry["size"]
        raw = data[entry["off"] : entry["off"] + stored_size]
        if entry["cs"]:
            try:
                content = zlib.decompress(raw, -15)
            except zlib.error as exc:
                raise SystemExit(f"解压 {entry['name']} 失败：{exc}") from exc
        else:
            content = raw

        if len(content) != entry["size"]:
            raise SystemExit(
                f"{entry['name']} 解压长度不符：期望 {entry['size']}，"
                f"实际 {len(content)}"
            )

        target = files_dir / entry["name"].replace("\\", "/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        extracted += 1
        print(f"提取 {entry['name']}（{len(content)} 字节）")

    print(f"完成：入口总数 {manifest['count']}，本次提取 {extracted} 个文件。")
    print(f"清单：{out_dir / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
