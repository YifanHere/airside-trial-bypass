#!/usr/bin/env python3
"""生成本地 HTTPS 伪服务器所需的 CA 和服务器证书。

生成的私钥只保存在本机 `local/certs/` 目录中，该目录已被 .gitignore 忽略，
不要提交或分享。CA 证书需要由 Setup-AirsideBypass.ps1 安装到本机受信任根。
"""

from __future__ import annotations

import argparse
import datetime
import pathlib
import sys

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
except ImportError as exc:  # pragma: no cover - 依赖缺失时给出清晰提示
    raise SystemExit(
        "缺少 cryptography 依赖，请先运行：python -m pip install -r requirements.txt"
    ) from exc

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_OUT_DIR = REPO_ROOT / "local" / "certs"
DOMAIN = "account.airsideatc.com"


def generate_private_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def write_private_key(key, path: pathlib.Path) -> None:
    path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    try:
        path.chmod(0o600)
    except OSError:
        pass


def build_certificates(out_dir: pathlib.Path) -> tuple:
    now = datetime.datetime.now(datetime.timezone.utc)

    ca_key = generate_private_key()
    ca_name = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Airside Local"),
            x509.NameAttribute(NameOID.COMMON_NAME, "Airside Local CA"),
        ]
    )
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    server_key = generate_private_key()
    server_name = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Airside Local"),
            x509.NameAttribute(NameOID.COMMON_NAME, DOMAIN),
        ]
    )
    server_cert = (
        x509.CertificateBuilder()
        .subject_name(server_name)
        .issuer_name(ca_name)
        .public_key(server_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        # 本地证书不需要跟随公共 CA 的 398 天限制，但这里仍采用较短有效期，
        # 避免长期留在一台机器上。
        .not_valid_after(now + datetime.timedelta(days=397))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(DOMAIN)]),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(server_key.public_key()),
            critical=False,
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    write_private_key(ca_key, out_dir / "ca.key")
    (out_dir / "ca.crt").write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    write_private_key(server_key, out_dir / "server.key")
    (out_dir / "server.crt").write_bytes(
        server_cert.public_bytes(serialization.Encoding.PEM)
    )
    return ca_cert, server_cert


def main() -> int:
    parser = argparse.ArgumentParser(description="生成本地伪服务器的 CA 与服务器证书")
    parser.add_argument(
        "--out", default=str(DEFAULT_OUT_DIR), help="证书输出目录（默认 local/certs）"
    )
    parser.add_argument("--force", action="store_true", help="已存在证书时强制覆盖")
    args = parser.parse_args()

    out_dir = pathlib.Path(args.out)
    expected_files = [
        out_dir / "ca.key",
        out_dir / "ca.crt",
        out_dir / "server.key",
        out_dir / "server.crt",
    ]
    if any(path.exists() for path in expected_files) and not args.force:
        raise SystemExit(
            f"{out_dir} 中已存在证书；如确需重新生成，请加 --force。"
            "重新生成后需要重新运行 Setup-AirsideBypass.ps1 安装新的 CA。"
        )

    ca_cert, server_cert = build_certificates(out_dir)
    print(f"CA 指纹（SHA256）：{ca_cert.fingerprint(hashes.SHA256()).hex()}")
    print(
        "CA 指纹（SHA1，供 PowerShell 使用）："
        f"{ca_cert.fingerprint(hashes.SHA1()).hex().upper()}"
    )
    print(f"服务器证书指纹（SHA256）：{server_cert.fingerprint(hashes.SHA256()).hex()}")
    print(f"证书目录：{out_dir}")
    print("注意：该目录包含私钥，切勿提交到 Git 或分享给他人。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
