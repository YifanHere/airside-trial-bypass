#!/usr/bin/env python3
"""把 BouncyCastle 中所有 Ed25519 验签入口改为直接返回 true。

Airside 的许可证和服务器响应使用 BouncyCastle 的 Ed25519 验签。只要把各级
公开/内部 Verify 方法入口的前两条 IL 指令改成：

    ldc.i4.1    ; 0x17，压入整数 1
    ret         ; 0x2A，返回

方法就会直接返回 true。注意：只能覆盖入口的两个字节，方法尾部必须保持原样；
如果把后续字节清零，CLR 会抛出“检测到无效程序”。

依赖：dnfile

用法：
    python patch_ed25519.py BouncyCastle.orig.dll BouncyCastle.patched.dll
"""

from __future__ import annotations

import argparse
import pathlib
import struct

import dnfile

# 需要替换为“返回 true”的验签方法
TARGETS = [
    ("Org.BouncyCastle.Math.EC.Rfc8032", "Ed25519", "ImplVerify"),
    ("Org.BouncyCastle.Math.EC.Rfc8032", "Ed25519", "Verify"),
    ("Org.BouncyCastle.Math.EC.Rfc8032", "Ed25519", "VerifyPrehash"),
    ("Org.BouncyCastle.Crypto.Parameters", "Ed25519PublicKeyParameters", "Verify"),
    ("Org.BouncyCastle.Crypto.Signers", "Ed25519Signer", "VerifySignature"),
]

# 当前版本 0.9.0.x 中对应的验签入口总数（4 个 ImplVerify、8 个 Verify、
# 8 个 VerifyPrehash、2 个 Ed25519PublicKeyParameters.Verify、
# 1 个 Ed25519Signer.VerifySignature）。
EXPECTED_METHOD_COUNT = 23
RETURN_TRUE = b"\x17\x2a"


def as_text(value) -> str:
    """兼容 dnfile 中不同版本的字符串包装类型。"""
    if hasattr(value, "value"):
        value = value.value
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def method_code_span(pe: dnfile.dnPE, rva: int) -> tuple[int, int]:
    """根据方法头的标志位计算第一条 IL 指令的文件偏移和代码大小。"""
    first = pe.get_data(rva, 1)[0]
    if (first & 0x03) == 0x02:
        # Tiny 方法头：低 2 位为 2，高 6 位为代码长度。
        return rva + 1, first >> 2
    if (first & 0x03) == 0x03:
        # Fat 方法头：大小由高 4 位表示，以 4 字节为单位。
        flags = struct.unpack("<H", pe.get_data(rva, 2))[0]
        header_size = (flags >> 12) * 4
        code_size = struct.unpack("<I", pe.get_data(rva + 4, 4))[0]
        return rva + header_size, code_size
    raise ValueError(f"无法识别的方法头标志：{first:#x}")


def patch_bouncycastle(input_path: pathlib.Path, output_path: pathlib.Path) -> list[dict]:
    """读取原始 DLL，枚举并修补所有目标方法，写出补丁后的 DLL。"""
    pe = dnfile.dnPE(str(input_path))
    tables = pe.net.mdtables

    patches: list[dict] = []
    for namespace, type_name, method_name in TARGETS:
        found_type = False
        for type_row in tables.TypeDef.rows:
            if (
                as_text(type_row.TypeNamespace) != namespace
                or as_text(type_row.TypeName) != type_name
            ):
                continue
            found_type = True
            for method_ref in type_row.MethodList:
                method = method_ref.row
                if as_text(method.Name) != method_name or not method.Rva:
                    continue
                code_rva, code_size = method_code_span(pe, method.Rva)
                code_offset = pe.get_offset_from_rva(code_rva)
                if code_size < len(RETURN_TRUE):
                    raise ValueError(
                        f"方法代码过短：{namespace}.{type_name}.{method_name}"
                    )
                patches.append(
                    {
                        "file_offset": code_offset,
                        "size": code_size,
                        "method": f"{namespace}.{type_name}.{method_name}",
                        "rva": method.Rva,
                    }
                )
                print(
                    f"目标 {namespace}.{type_name}.{method_name} "
                    f"RVA={method.Rva:#x} 文件偏移={code_offset:#x} 大小={code_size}"
                )
        if not found_type:
            raise SystemExit(f"找不到类型：{namespace}.{type_name}")

    if len(patches) != EXPECTED_METHOD_COUNT:
        raise SystemExit(
            f"预期找到 {EXPECTED_METHOD_COUNT} 个验签入口，实际找到 {len(patches)} 个；"
            "请确认 BouncyCastle 版本是否与当前 Airside 版本匹配。"
        )

    data = bytearray(input_path.read_bytes())
    for patch in patches:
        offset = patch["file_offset"]
        # 只写入口两条指令，绝对不要清空方法尾部。
        data[offset : offset + len(RETURN_TRUE)] = RETURN_TRUE

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(bytes(data))
    print(f"已写入补丁版 BouncyCastle：{output_path}（{len(patches)} 个方法）")
    return patches


def main() -> int:
    parser = argparse.ArgumentParser(description="给 BouncyCastle 的 Ed25519 验签入口打补丁")
    parser.add_argument("input", help="原始 BouncyCastle.Cryptography.dll")
    parser.add_argument("output", help="补丁后的 DLL 输出路径")
    args = parser.parse_args()
    patch_bouncycastle(pathlib.Path(args.input), pathlib.Path(args.output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
