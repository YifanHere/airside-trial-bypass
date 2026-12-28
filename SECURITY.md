# 安全策略

## 支持范围

本项目只针对 [README](README.md) 中列出的 Airside 版本。Airside 更新后二进制哈希和内部结构会变化，旧补丁不保证可用，也不会自动适配新版本。

## 敏感数据

请勿在 Issue、Pull Request、提交信息、截图或日志中发布以下内容：

- `%APPDATA%\Airside\licence.json`、`local\decrypted\licence.json.dec` 及 `local\backup\` 中的文件；
- 账号邮箱、machine 标识、许可证 ID、JWT、签名或 DPAPI 数据；
- `local\certs\` 中的本地 CA、服务器证书及私钥；
- 原始或修改后的商业可执行文件、程序集。

报告问题时，只提供脱敏后的错误信息、Airside 版本、原始文件 SHA256，以及已经移除上述敏感数据的日志片段。

## 报告渠道

本仓库为公开研究项目。涉及敏感信息的问题请使用 GitHub 的私密漏洞报告功能（仓库 **Security** 页面中的 **Report a vulnerability**）提交；普通问题可以通过 Issue 反馈。不要在公开 Issue、讨论或截图中披露本机许可证、私钥或修改后的商业二进制。
