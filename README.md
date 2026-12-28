# Airside Trial Bypass

如有条件，请优先支持正版！

[![License: MITNC-1.1 + Anthropic/Claude Exclusion](https://img.shields.io/badge/License-MITNC--1.1%20%2B%20Anthropic%2FClaude%20Exclusion-red.svg)](LICENSE)

面向 **Airside ATC Simulator**（Microsoft Flight Simulator 2024 插件）的本地 60 分钟试用期绕过工具。项目通过修补本机客户端、生成本地许可证并模拟账号服务器，让试用期已经结束的本机仍能启动模拟器。

> **使用范围与免责声明**：本项目仅用于你在本机合法安装的 Airside 副本，进行互操作、安全与逆向工程研究。请勿分发修改后的商业程序集，也不要将它用于绕过他人的授权。本项目与 Airside 官方及 Microsoft 无关，不包含任何官方可执行文件、许可证、账号数据或私钥；本地服务器和证书只用于将本机流量指向本机。使用者应自行确保使用行为符合当地法律、软件许可条款及第三方服务条款，并自行承担相关风险。

## 当前支持版本

| 组件 | 版本 | 原始文件 SHA256 |
| --- | --- | --- |
| `Airside.exe` | 0.9.0.0 | `24A56B1822D649C123A64466ABC8457173D6138FF5F8232BD2FC1B2A34851A3B` |
| `AirsideLauncher.exe` | 0.9.0.1 | `6E931E3DA0DCBA582A4DE481685DAFBA4BDFA39BB443184F100C9A90891E733F` |

初始化脚本会校验原始文件的 SHA256；版本不匹配时会中止，避免把补丁写到不兼容的版本上。Airside 更新后需要重新适配并更新本仓库。

## 项目状态

- 已验证（作者实际测试）：试用期截止后，启动器可正常放行，模拟器能够正常启动并运行。
- 已知限制：`/api/credits/open` 对应的 X25519 加密会话通道尚未完整复现。本地服务器目前只返回成功，模拟器会周期性重试该接口；它不影响模拟器打开，但在线燃料、在线会话或 Realistic voice 等相关功能可能不完整。

## 环境要求

- Windows 10/11 x64。
- 已安装 **Airside ATC Simulator**，并至少正常启动过一次（需要 `%APPDATA%\Airside\licence.json` 存在）。
- PowerShell 7（`pwsh`）。
- Python 3.11 或更高版本，或者已经安装 `uv`。初始化脚本会优先使用 `uv` 创建 `.venv` 并安装依赖。
- 首次初始化依赖安装需要联网。
- 初始化与卸载需要管理员权限；日常启动本地伪服务器不需要管理员权限。

## 快速开始

1. 确认 Airside 已经安装，并且正常打开过一次。
2. 将本仓库放到任意本地目录。
3. 双击 **`Setup-AirsideBypass.cmd`**（会自动请求管理员权限）。脚本会完成：
   - 备份原始 `Airside.exe`、`AirsideLauncher.exe` 和当前许可证到 `local\backup\`；
   - 创建 Python 虚拟环境并安装依赖；
   - 提取并修补 BouncyCastle，生成补丁版可执行文件；
   - 生成并信任本地 CA，把 `account.airsideatc.com` 指向 `127.0.0.1`；
   - 把补丁版可执行文件安装到 Airside 安装目录。
4. 双击 **`Start-AirsideBypass.cmd`**。脚本会检查环境、启动本地伪服务器，并打开 Airside 启动器。
5. 在启动器中进入 **Airside ATC Simulator Installed** 页面，点击 **START**。

如果希望开机后直接使用原来的 Airside 图标，可以在 Windows 的 `shell:startup` 中创建一个指向 `Start-FakeAirsideServer.cmd` 的快捷方式。

也可以直接使用 PowerShell：

```powershell
.\Setup-AirsideBypass.ps1
.\Start-AirsideBypass.ps1
.\Uninstall-AirsideBypass.ps1
```

## 目录结构

```text
airside-trial-bypass/
├─ Setup-AirsideBypass.ps1 / .cmd      首次初始化（管理员）
├─ Start-AirsideBypass.ps1 / .cmd      启动本地服务器与启动器
├─ Start-FakeAirsideServer.cmd         只启动本地伪服务器
├─ Uninstall-AirsideBypass.ps1 / .cmd  还原修改（管理员）
├─ server/
│  ├─ fake_airside_server.py           本地 HTTPS 账号服务器
│  ├─ make_fake_server_certs.py        本地 CA / 服务器证书生成器
│  └─ fixtures/                        无个人信息的示例响应
├─ tools/
│  ├─ extract_bundle.py                解析并提取 .NET 单文件包
│  ├─ patch_ed25519.py                 BouncyCastle Ed25519 验签补丁
│  ├─ patch_airside_bundle.py          写入模拟器单文件包
│  └─ repack_launcher_bc.py            重建启动器压缩包与偏移
├─ docs/
│  ├─ HOW_IT_WORKS.md                  技术原理
│  └─ TROUBLESHOOTING.md               常见问题
├─ requirements.txt                    Python 依赖
└─ local/                              本地运行数据（不会提交到 Git）
```

## 本地数据与安全

所有本机敏感数据都放在 **`local\`** 目录中，并已被 `.gitignore` 排除：

- `local\backup\`：原始可执行文件、许可证备份、hosts 备份；
- `local\decrypted\licence.json.dec`：解密后的本机许可证；
- `local\certs\`：本地 CA 和服务器证书、**私钥**；
- `local\build\`：补丁构建产物；
- `local\logs\`：本地伪服务器日志。

请不要提交 `local\` 目录中的任何文件，也不要把本机许可证、私钥或修改后的商业程序集上传到公开仓库。

本地伪服务器只监听 `127.0.0.1:443`；本项目不会连接或修改 Airside 的远程服务器。

## 已知限制与注意事项

- **仅支持 0.9.0.0 / 0.9.0.1 版本**。应用更新后原始文件哈希会变化，初始化脚本会拒绝继续。
- 如果 443 端口被其他程序占用，`Start-AirsideBypass.ps1` 会报错退出。请先停止占用该端口的程序。
- 如果系统启用了 HTTP 代理，启动器的请求可能绕过 hosts 映射；请为 `account.airsideatc.com` 设置直连，或暂时关闭系统代理。
- 本地 CA 安装在本机受信任根存储区。初始化脚本会自动替换同名的旧 `Airside Local CA`，卸载脚本会将它移除。
- `/api/credits/open` 仍处于部分实现状态，详见 `docs/HOW_IT_WORKS.md`。

## 还原/卸载

以管理员身份运行 **`Uninstall-AirsideBypass.cmd`** 或 `Uninstall-AirsideBypass.ps1`。脚本会：

- 停止 Airside、启动器和本地伪服务器；
- 移除 hosts 中由本项目添加的映射；
- 从本机受信任根和当前用户受信任根中移除 `Airside Local CA`；
- 从 `local\backup\` 恢复原始可执行文件和许可证。

`local\` 目录中的备份、日志和证书文件会保留，确认不再需要后可以手动删除。

## 更多文档

- [技术原理](docs/HOW_IT_WORKS.md)
- [常见问题](docs/TROUBLESHOOTING.md)
- [安全策略](SECURITY.md)
- [更新日志](CHANGELOG.md)

## 许可证

本项目采用 **MIT + No Capture License (MITNC-1.1)**，并在其基础上追加 **Anthropic / Claude 具名排除条款**，完整条款见 [LICENSE](LICENSE)。该修改版许可证在 SPDX 中标识为 `LicenseRef-MITNC-1.1-NoClaude`。

- MITNC 的 “NC” 指 **No Capture**，不是 NonCommercial。它对符合 “Excluded Party” 定义的 AI 实验室及相关主体不授予权利，并保留文本与数据挖掘权。
- 本仓库在上游 MITNC-1.1 基础上新增 Section 3，明确将 Anthropic, PBC 及其关联实体、人员和 Claude 相关产品/服务列为 Excluded Party；无论其是否符合上游的行为排除标准，均不向其授予许可证权利，且不适用 30 天 cure（Section 2(d) 的独立被许可方临时使用例外不受影响）。
- 该许可证属于 source-available（源码可用），不是 OSI 认可的开源许可证，GitHub 会将其显示为 “Other”。
- 上游曾使用 “MIT + No Claude License（MITNC-1.0）” 名称；本项目结合了 1.1 的行为排除条款和 1.0 的具名排除思路。
- 许可证仅适用于本仓库的源码和文档，不授予任何 Airside、Microsoft 或其他第三方软件的权利；上游原文来自 [the-shop/mitnc v1.1](https://github.com/the-shop/mitnc/blob/v1.1/LICENSE)，本项目对许可证文本的修改见 [LICENSE](LICENSE) Section 3。
