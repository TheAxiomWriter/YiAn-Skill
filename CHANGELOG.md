# 更新记录 · Changelog

## [v0.1.1](https://github.com/TheAxiomWriter/YiAn-Skill/releases/tag/v0.1.1)

- 修正标准技能的单页示例。`--expect` 在提取正文中区分大小写地匹配，标题由单独的 `title` 字段提供。新增回归用例覆盖标题与正文的区别。
- 在新版安装包中运行 `python3 -I -B install.py codex --upgrade`，可离线更新未修改的标准技能说明。使用原客户端名与原安装范围。已修改的文件会触发停止。
- 补充[实测记录](docs/verification.md)与[兼容性说明](docs/compatibility.md)，区分终端、客户端和用户回传。普通 Muse 无需重装，读取脚本与浏览器 v0.2.0 保持不变。

The standard example now checks body text and explains how to inspect titles. The installer can update an unmodified v0.1.0 skill offline. This release adds anonymized field reports and regression tests. Existing Muse users can keep their installation.

## [v0.1.0](https://github.com/TheAxiomWriter/YiAn-Skill/releases/tag/v0.1.0)

首版提供标准 Agent Skill、普通 Muse 适配包、受限批量读取、按需 JavaScript、代理检查，以及带 SHA-256 校验的 Linux 安装流程。

Initial release with standard and Muse skill bundles, bounded public URL reading, optional JavaScript and a pinned Linux installer.
