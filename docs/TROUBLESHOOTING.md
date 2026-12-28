# 常见问题

## 启动器仍然显示 `licence not valid`

1. 确认已经运行过 `Setup-AirsideBypass.cmd`，并且使用管理员权限完成了初始化。
2. 确认本地伪服务器正在运行：

   ```powershell
   Invoke-RestMethod https://account.airsideatc.com/health
   ```

   正常应返回：

   ```json
   { "ok": true, "service": "airside-local", "version": 1 }
   ```

3. 检查 hosts 文件是否包含：

   ```text
   127.0.0.1 account.airsideatc.com
   ```

4. 确认 `%LOCALAPPDATA%\Airside\Airside.exe` 和 `AirsideLauncher.exe` 是补丁版本。重新运行 `Setup-AirsideBypass.ps1` 会重新生成并安装补丁。

## 启动器提示“无法连接服务器”或 `Could not finish`

- 本地 CA 可能没有安装到受信任根。重新以管理员身份运行 Setup。
- 443 端口可能被其他程序占用。执行：

  ```powershell
  Get-NetTCPConnection -State Listen -LocalPort 443
  ```

  结束占用该端口的程序后重新启动本地伪服务器。
- 系统 HTTP 代理可能绕过了 hosts 映射。为 `account.airsideatc.com` 设置直连，或暂时关闭系统代理。

## 点击 `START` 后模拟器闪退

1. 先确认没有其他程序占用 443 端口。
2. 检查 `local\logs\fake_server_requests.log` 中是否出现 `/api/release`、`/api/refresh`、`/api/session` 等请求。
3. 确认初始化时没有跳过 `-SkipNetworkSetup`。
4. 确认安装的 Airside 版本仍是 0.9.0.0 / 0.9.0.1；版本不符时补丁哈希检查会失败。

## 如何完全清理

运行 `Uninstall-AirsideBypass.cmd` 后，脚本会恢复原始可执行文件和许可证、移除 hosts 映射和 `Airside Local CA`。确认不再需要后，可以手动删除整个 `local\` 目录。

## 如何重新创建 Python 环境

删除 `.venv` 后重新运行 `Setup-AirsideBypass.ps1`；也可以手动执行：

```powershell
uv venv .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```

如果没有 `uv`：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 为什么 `/api/credits/open` 一直重试

该接口对应真实的 X25519 加密会话通道，目前只实现了返回成功的占位响应。模拟器会在后台重试，但不会因此关闭。详见 [HOW_IT_WORKS.md](HOW_IT_WORKS.md) 的“尚未实现的加密会话通道”一节。
