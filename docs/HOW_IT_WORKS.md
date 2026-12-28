# 技术原理

本文记录本项目绕过 Airside 60 分钟试用期的主要技术点。所有分析都针对本机已合法安装的 Airside 0.9.0.0 / 启动器 0.9.0.1。

## 1. 单文件 .NET 程序包

`Airside.exe` 和 `AirsideLauncher.exe` 都是 .NET 10 单文件自包含程序，捆绑包格式版本为 6.0。可执行文件中有一个固定的 32 字节标记：

```text
8b1202b96a612038727b930214d7a03213f5b9e6efae3318ee3b2dce24b36aae
```

标记前 8 字节保存“包头”的绝对文件偏移。包头依次包含版本、文件数量、包 ID、依赖清单与运行时配置的偏移，以及每个条目的：

- `off`：条目数据在文件中的偏移；
- `size`：未压缩大小；
- `cs`：压缩大小，未压缩时为 0；
- `type`：条目类型；
- `name`：条目名称。

`tools/extract_bundle.py` 实现了上述格式的解析与提取。

## 2. 两个程序中的 BouncyCastle

两个可执行文件都带有 `BouncyCastle.Cryptography.dll`，但存储方式不同：

- `Airside.exe` 中的 BouncyCastle 条目 **未压缩**（`cs=0`），因此可以直接按未压缩文件的偏移打补丁。
- `AirsideLauncher.exe` 中的 BouncyCastle 条目使用 **原始 Deflate 压缩**（`cs > 0`）。直接在压缩数据区域按未压缩偏移改字节，实际加载的程序集不会改变。

启动器中的压缩条目必须解压、替换、重新压缩，然后更新后续所有条目的偏移。`tools/repack_launcher_bc.py` 负责这一过程，并更新：

- 包头中所有位于 BouncyCastle 之后的条目偏移；
- `deps.json` / `runtimeconfig.json` 的偏移；
- 可执行文件标记前的包头偏移。

包头之后的原始尾部数据（PE 证书表）会原样保留。

## 3. Ed25519 验签补丁

客户端使用 BouncyCastle 的 `Ed25519Signer` 验证许可证及服务器响应。`tools/patch_ed25519.py` 会找到以下 23 个验签入口，并把方法入口的前两条 IL 指令替换为：

```text
17 2A    ; ldc.i4.1; ret，直接返回 true
```

目标包括：

- `Ed25519.ImplVerify` 的 4 个重载；
- `Ed25519.Verify` 的 8 个重载；
- `Ed25519.VerifyPrehash` 的 8 个重载；
- `Ed25519PublicKeyParameters.Verify` 的 2 个重载；
- `Ed25519Signer.VerifySignature` 的 1 个入口。

**注意：只能覆盖入口两个字节，不能清空方法尾部。** 把后续 IL 字节清零会让 CLR 抛出“检测到无效程序”（`InvalidProgramException`）。

`tools/patch_airside_bundle.py` 负责把补丁版程序集写进未压缩的模拟器包；`tools/repack_launcher_bc.py` 负责重建启动器的压缩包。

## 4. 许可证文件

本机许可证位于 `%APPDATA%\Airside\licence.json`。文件以 ASCII 前缀 `AIRSIDE-LOCAL/1\n` 开头，后面是 DPAPI 保护的 JSON 数据块，保护范围是当前 Windows 用户，熵为：

```text
airside, kept for itself: the licence
```

解密后的 JSON 包含 `licence`、`machine`、`blob`、`expires`、`signed_in`、`seen_utc` 等字段。`blob` 由 `base64url(payload).base64url(signature)` 组成，payload 中是 `exp`、`iat`、`kid`、`kind`、`lic`、`mach`、`v` 等声明。

本地伪服务器的 `/api/refresh` 会：

1. 读取本机原始许可证（由初始化脚本解密到 `local\decrypted\licence.json.dec`）；
2. 复用原许可证编号、`machine` 和原签名；
3. 把 `kind` 改为 `paid`，`exp` 改为 2036-01-01；
4. 刷新 `iat`、`written`、`signed_in`、`seen_utc`；
5. 返回给启动器，由启动器写回 `licence.json`。

因为两个客户端的 Ed25519 验签已经被绕过，所以保留原始签名也能通过校验。

## 5. 本地账号服务器

启动器会访问 `https://account.airsideatc.com`。初始化脚本将该域名在 hosts 中映射到 `127.0.0.1`，并用本地 CA 签发 `account.airsideatc.com` 的服务器证书；CA 证书安装到本机受信任根。

`server/fake_airside_server.py` 在 `127.0.0.1:443` 提供 HTTPS，主要接口如下：

| 方法与路径 | 作用 | 返回 |
| --- | --- | --- |
| `GET /health` | 健康检查 | `{"ok": true, "service": "airside-local", "version": 1}` |
| `GET /api/news` | 新闻列表 | `server/fixtures/news.json` 或空列表 |
| `POST /api/release` | 启动放行 | `{"ok": true}` |
| `POST /api/refresh` | 刷新许可证 | 2036 年到期的 `paid` 许可证 |
| `POST /api/account` | 账号状态 | `server/fixtures/fake_account.json` |
| `POST /api/session` | 会话/燃料心跳 | `server/fixtures/fake_session.json` |
| `POST /api/notices`、`/api/layouts/notices` | 通知 | `{"ok": true, "notices": []}` |
| `POST /api/credits/open` | 加密会话通道 | 目前仅返回 `{"ok": true}` |
| 其它 `/api/*` | 兼容占位 | `{"ok": true}` |

其中 `/api/account` 返回 `edition: "standard"`、`demoMinutesLeft: null`、`demo: false`；`/api/session` 返回 `played_min: 0`、`fuel.demo: false`。这样启动器会认为账号是已购买状态，而不是试用中。

### 尚未实现的加密会话通道

`/api/credits/open` 对应一个基于 X25519 的加密握手：客户端发送临时公钥和 nonce，真实服务器会返回加密载荷和 MAC。该接口的完整响应格式和会话密钥派生尚未复现。目前模拟器会周期性重试该接口，但不会因此关闭；它可能导致在线燃料、在线会话或 Realistic voice 等联网功能不可用。

## 6. 初始化流程

`Setup-AirsideBypass.ps1` 的完整流程：

1. 检查管理员权限；不是管理员时自动请求提权。
2. 校验安装目录中的原始 `Airside.exe` 和 `AirsideLauncher.exe` 的 SHA256；首次备份到 `local\backup\`。
3. 备份当前许可证，并用 DPAPI 解密到 `local\decrypted\licence.json.dec`。
4. 使用 `uv`（或系统 Python）创建 `.venv`，安装 `requirements.txt` 中的依赖。
5. 提取两个单文件包中的 BouncyCastle，生成补丁版程序集，重建两个补丁版可执行文件。
6. 生成 `local\certs\` 下的本地 CA 和服务器证书；把 CA 安装到 `Cert:\LocalMachine\Root`。
7. 备份 hosts，添加 `127.0.0.1 account.airsideatc.com` 映射，并刷新 DNS 缓存。

## 7. 适用版本与偏移

本项目的方法枚举依赖 BouncyCastle 的程序集元数据，而不是硬编码 IL 偏移；但单文件包条目、原始文件哈希和补丁数量仍按当前版本假定。初始化脚本会检查：

- 原始 `Airside.exe` / `AirsideLauncher.exe` 的 SHA256；
- 两个包中的 BouncyCastle 是否一致；
- 是否找到预期的 23 个验签入口。

任一检查失败都会中止，不会把不完整的补丁写入安装目录。
