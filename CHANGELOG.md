# 更新记录 · Changelog

## [v0.1.2](https://github.com/TheAxiomWriter/YiAn-Skill/releases/tag/v0.1.2)

- 绑定 YiAn v0.2.1。静态检查需要零跳转，条件 JS 重试禁止重定向，中文路径按编码后的 URL 匹配。
- 安装器在不支持的 TLS 代理配置下于联网前停止。可用 `--archive` 离线安装。保留浏览器端的 TLS 代理支持和双重 SHA-256 校验。
- 统一代理变量优先级和特殊地址检查，区分网络与归档错误。批量输入允许行首尾的空格与制表符，单个运行器超时不阻断其他主机。
- v0.1.0、v0.1.1 用户按 [README](README.md) 分两步升级技能和引擎。升级先检查整套受管文件，保留无关文件和旧版引擎。普通 Muse 也需要升级。

## [v0.1.1](https://github.com/TheAxiomWriter/YiAn-Skill/releases/tag/v0.1.1)

- 修正标准技能的单页示例。`--expect` 在提取正文中区分大小写地匹配，标题由单独的 `title` 字段提供。新增回归用例覆盖标题与正文的区别。
- 在新版安装包中运行 `python3 -I -B install.py codex --upgrade`，可离线更新未修改的标准技能说明。使用原客户端名与原安装范围。已修改的文件会触发停止。
- 补充[实测记录](docs/verification.md)与[兼容性说明](docs/compatibility.md)，区分终端、客户端和用户回传。普通 Muse 无需重装，读取脚本与浏览器 v0.2.0 保持不变。

The standard example now checks body text and explains how to inspect titles. The installer can update an unmodified v0.1.0 skill offline. This release adds anonymized field reports and regression tests. Existing Muse users can keep their installation.

## [v0.1.0](https://github.com/TheAxiomWriter/YiAn-Skill/releases/tag/v0.1.0)

首版提供标准 Agent Skill、普通 Muse 适配包、受限批量读取、按需 JavaScript、代理检查，以及带 SHA-256 校验的 Linux 安装流程。

Initial release with standard and Muse skill bundles, bounded public URL reading, optional JavaScript and a pinned Linux installer.
