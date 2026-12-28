#!/usr/bin/env python3
"""把补丁版 BouncyCastle 写入模拟器单文件包。

模拟器 Airside.exe 中的 BouncyCastle.Cryptography.dll 是未压缩存储的，因此
可以直接把补丁后的完整程序集覆盖到清单记录的文件区域。启动器中的同名程序集
是压缩存储的，不能使用本脚本，应改用 repack_launcher_bc.py。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description="把补丁版 BouncyCastle 写入 Airside.exe")
    parser.add_argument("--input", required=True, help="原始 Airside.exe")
    parser.add_argument("--manifest", required=True, help="extract_bundle.py 生成的清单")
    parser.add_argument("--patched-bc", required=True, help="补丁后的 BouncyCastle DLL")
    parser.add_argument("--output", required=True, help="补丁后的 Airside.exe")
    args = parser.parse_args()

    manifest = json.loads(pathlib.Path(args.manifest).read_text(encoding="utf-8"))
    matches = [
        entry
        for entry in manifest["entries"]
        if entry["name"].replace("\\", "/").endswith("BouncyCastle.Cryptography.dll")
    ]
    if len(matches) != 1:
        raise SystemExit(f"清单中 BouncyCastle 条目数量异常：{len(matches)}")

    entry = matches[0]
    if entry["cs"]:
        raise SystemExit("该文件中的 BouncyCastle 是压缩存储的，请改用 repack_launcher_bc.py")

    source = pathlib.Path(args.input).read_bytes()
    patched_bc = pathlib.Path(args.patched_bc).read_bytes()
    if len(patched_bc) != entry["size"]:
        raise SystemExit(
            f"补丁版 BouncyCastle 大小不符：期望 {entry['size']}，实际 {len(patched_bc)}"
        )

    output = bytearray(source)
    start = entry["off"]
    end = start + entry["size"]
    if end > len(output):
        raise SystemExit("BouncyCastle 条目超出可执行文件末尾")
    output[start:end] = patched_bc

    output_path = pathlib.Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(bytes(output))

    # 回读验证，确保写入位置与内容正确。
    check = output_path.read_bytes()
    if check[start:end] != patched_bc:
        raise SystemExit("回读校验失败：BouncyCastle 写入内容不一致")

    print(f"已生成补丁版模拟器：{output_path}")
    print(f"SHA256：{sha256(check)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
