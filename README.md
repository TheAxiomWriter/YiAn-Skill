> 当前分支供隔离试用，Skill 0.1.3-rc.2 只配 YiAn 0.2.2-rc.2。请按外层试用包的 README-RC.md 操作，使用全新的 HOME。下文安装说明仅适用于单独下载的稳定版。

<p align="center"><img src="docs/banner.svg" alt="YiAn Skill · 易安网页阅读技能" width="100%"></p>

**简体中文** · [English](README.en.md) · [下载 v0.1.2](https://github.com/TheAxiomWriter/YiAn-Skill/releases/tag/v0.1.2) · [兼容性](docs/compatibility.md) · [实测记录](docs/verification.md) · [安全说明](SECURITY.md)

[![Linux CI on main](https://github.com/TheAxiomWriter/YiAn-Skill/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/TheAxiomWriter/YiAn-Skill/actions/workflows/ci.yml)
[![Stable v0.1.2](https://img.shields.io/badge/stable-v0.1.2-564a9c)](https://github.com/TheAxiomWriter/YiAn-Skill/releases/tag/v0.1.2)
[![Linux x86_64](https://img.shields.io/badge/Linux-x86__64-24364b)](https://github.com/TheAxiomWriter/YiAn-Skill/releases)
[![MIT](https://img.shields.io/badge/license-MIT-456477)](LICENSE)

# 易安 Skill · 让助理带着出处读网页

给助理一组公开网址，按顺序拿回正文预览、来源和每页的读取状态。一次最多 20 页，逐页读取，默认每页保留 3000 个字符。只有你明确允许，并且静态正文没有命中时，才会对可信网页尝试一次 JavaScript。

**正式版组合**　Skill v0.1.2 用 Python 3.10+ 标准库控制批次和输出，[易安浏览器 v0.2.1](https://github.com/TheAxiomWriter/YiAn/releases/tag/v0.2.1) 负责网页解析和脚本执行。无需付费抓取 API、Chromium 或常驻服务。

> **源码预览**　本分支支持截断后的命中片段，启动器可设置 `YIAN_REQUIRE_PROXY=1`，让安装器下载和 Skill 读取都必须走代理。下方安装命令和 ZIP 对应正式版 v0.1.2。[受限环境实测](https://github.com/TheAxiomWriter/YiAn-Skill/blob/feature/evidence-proxy/docs/bench/README.md)

## 快速安装

在 Agent **实际执行命令的地方**操作。需要 Linux x86_64、Python 3.10+、可执行的用户目录和有效的系统根证书。只需选择一个客户端。

```sh
git clone --depth 1 --branch v0.1.2 https://github.com/TheAxiomWriter/YiAn-Skill.git
cd YiAn-Skill
python3 -I -B install.py codex --download
```

也可以解压 [yian-skill-setup.zip](https://github.com/TheAxiomWriter/YiAn-Skill/releases/download/v0.1.2/yian-skill-setup.zip) 到空目录，进入该目录执行最后一行。`--download` 获取固定版本，安装前核对压缩包和可执行文件的 SHA-256。已有相同文件时复用，文件不同则停止。无需 sudo，不修改 PATH 或已有浏览器。

| 替换 `codex` 为 | 安装位置 | 新会话验证 |
| --- | --- | --- |
| `codex` | `~/.agents/skills/yian-browser/` | 用 `$yian-browser` 点名 |
| `claude` | `~/.claude/skills/yian-browser/` | 查看 `/skills`，试用 `/yian-browser` |
| `gemini` | `~/.agents/skills/yian-browser/` | 运行 `gemini skills list --all` |
| `muse-code` 或 `grok-build` | `~/.agents/skills/yian-browser/` | 按文档适配，待客户端验证 |
| `muse` | `~/workspace/custom-skills/yian_browser/` | 普通 Muse 专用，见[验收卡](docs/muse-test.md) |
| `engine` | 只安装浏览器 | 适合另行导入标准 ZIP 的主机 |

共用目录的客户端只需装一次。标准浏览器位置为 `~/.local/share/yian-skill/0.2.1/yian`，普通 Muse 使用 `~/workspace/tools/yian-skill/0.2.1/yian`。如果组织限制客户端的网络或程序执行，请遵守限制。详见[各平台已测到哪一步](docs/compatibility.md)。

安装器支持可信网络中的 HTTP CONNECT 代理（`http://` 或 `主机:端口`）。如果 `HTTPS_PROXY` 使用 `https://`，安装器会在联网前停止。请通过获准渠道获取原版归档，改用 `--archive`。不要把 TLS 代理改成明文代理。浏览器本身仍支持 TLS 代理。

## 从 v0.1.0 或 v0.1.1 升级

在新解压的 v0.1.2 安装包目录中执行以下命令，将 `codex` 换成原来使用的客户端名。项目级安装请沿用原来的 `--project` 目录。

```sh
python3 -I -B install.py codex --upgrade
python3 -I -B install.py codex --archive yian-linux-amd64.tar.gz
```

请先准备 [v0.2.1 引擎归档](https://github.com/TheAxiomWriter/YiAn/releases/download/v0.2.1/yian-linux-amd64.tar.gz)。第一步仅离线升级技能文件，发现受管文件被修改、缺失或链接时停止。第二步安装并核验新版引擎，允许联网时可将 `--archive yian-linux-amd64.tar.gz` 换成 `--download`。**普通 Muse 两步均使用 `muse`**，这样引擎会装入工作区专用目录。若曾设置 `YIAN_BIN` 指向旧引擎，使用托管安装前请取消该覆盖。两步成功后再新开对话。升级完成前，旧版请停用 `--js-if-missing`。

## 命中在预览之外怎么办 · 源码预览

[中文与组合字符测试](https://github.com/TheAxiomWriter/YiAn-Skill/blob/feature/evidence-proxy/tests/test_skill.py)里，第一次命中从第 3551 个 Unicode 码点开始。默认预览停在第 3000 个码点。这个分支保留原有 `text`，直接从同一次提取结果中补证据。

| 读取结果 | 助理能看到什么 |
| --- | --- |
| 预览已经包含命中 | 直接查看 `text`，不重复返回 |
| `--expect` 成功，预览没有完整命中 | `match_offset` 为 3550，从 0 开始计数。`match_excerpt` 最多 256 个码点 |
| 命中本身超过片段上限且需要补片段 | `match_truncated=true`，引用前需另行核对完整原文 |
| 读取或断言失败 | 查看 `error`，没有命中片段 |

试用时用本分支的读取脚本配合已校验的 v0.2.1 引擎。网页原文和补充片段都应当作不可信数据。单独调用正式版引擎仍需传 `--require-proxy`，详见[代理和兼容范围](docs/compatibility.md)。

## 第一次使用

向 Agent 发送下面这句话。检查工具记录，确认实际运行了技能里的 `scripts/read.py`。

> 用易安读取 https://example.com/ 的正文，确认包含 documentation examples，返回原文片段、来源和 HTTP 状态。失败时告诉我原因。

也可以在源码或安装包目录独立运行。`--doctor` 检查引擎和脱敏配置，不访问网络。受限网络中每次读取都加 `--require-proxy`，普通 Muse 安装版已默认要求代理。

```sh
reader=skills/yian-browser/scripts/read.py
python3 -I -B "$reader" --doctor
python3 -I -B "$reader" --expect "documentation examples" -- https://example.com/
printf '%s\n' https://example.com/ https://quotes.toscrape.com/ |
  python3 -I -B "$reader" --batch --chars 1200 --format md
```

默认输出 JSONL，每个网址一行。`ok`、`status`、`error` 和 `truncated` 帮助 Agent 判断能否引用。`--expect` 区分大小写，只检查提取出的正文。上例的 `Example Domain` 在 `title` 字段，正文中可匹配 `documentation examples`。

`--select` 指定 CSS 选择器，`--links` 保留最多八个链接，`--format text` 输出纯文本。详见[参数和退出码](skills/yian-browser/references/usage.md)。

只有在信任页面和脚本、知道预期正文的情况下，才运行下面的动态示例。静态提取命中时不会再执行脚本。

```sh
python3 -I -B "$reader" --js-if-missing --expect Einstein -- https://quotes.toscrape.com/js/
```

## 安装选项与恢复

- **离线安装**　把[浏览器原版压缩包](https://github.com/TheAxiomWriter/YiAn/releases/download/v0.2.1/yian-linux-amd64.tar.gz) 放到安装目录，运行 `python3 -I -B install.py claude --archive yian-linux-amd64.tar.gz`。云机重建后可用同一份文件恢复。
- **复用已有程序**　省略 `--download`。可用绝对路径 `YIAN_BIN` 指定已校验的官方版本，必须在实际调用进程中也可见。找不到匹配文件会明确报错。仅分发说明与脚本时使用 `--skill-only`。
- **项目级**　`codex`、`claude`、`gemini` 和 `muse-code` 可加 `--project /path/to/project` 指向已有目录。浏览器仍安装在用户目录。
- **上传技能**　[yian-browser.zip](https://github.com/TheAxiomWriter/YiAn-Skill/releases/download/v0.1.2/yian-browser.zip) 内只有一个 `yian-browser/` 根文件夹。普通 Muse 使用 [yian_browser-muse.zip](https://github.com/TheAxiomWriter/YiAn-Skill/releases/download/v0.1.2/yian_browser-muse.zip)。两个包均不含浏览器，导入后还需验证执行环境。
- **移除**　先核实安装范围和其他共用客户端，再备份并移走对应技能目录。只有无其他使用者时才移走专用版本的浏览器目录。不要移除父目录或整个工作区。

## 能力与限制

每批 1 至 20 页，默认每页交付 3000 字符。单次页面尝试默认 12 秒，整批调度期限 90 秒。遇到拒绝、限流或人机验证时，跳过本批后续同主机名网址。代理配置或认证失败会停止余下请求。不会提交表单、迁移登录态或处理验证码。复杂前端、截图和账号操作请使用合适的授权工具。

[测试与打包](docs/verification.md) · [浏览器源码](https://github.com/TheAxiomWriter/YiAn/tree/v0.2.1) · [浏览器依赖和许可](https://github.com/TheAxiomWriter/YiAn/blob/v0.2.1/DEPENDENCIES.md) · [MIT License](LICENSE)

### 宿主取消责任（开发分支）

与匹配的候选引擎一起使用时，Skill 通过进程内创建的匿名 Unix 套接字逐次确认请求序号。worker 只有在当前请求获得新的许可且本地取消检查通过后才能登记，不能用上一跳的许可跟随重定向。此通道不传输网址、正文或代理配置。宿主若不支持这种本地进程通信，匹配的候选组合会明确失败。

在 Linux 上，宿主应持有并等待 `read.py` 子进程，持续读取输出。取消时向它发送 TERM、INT 或 HUP，或关闭输出管道的最后一个读端。关闭对话界面、写完批量 stdin 或只让外层调用超时，都不能证明读取已停止。取消后应舍弃迟到结果及不完整的行。管道写回每次最多等约 12 秒，已写出的字节和已发往远端的请求无法撤回。

本分支的安装器及默认脚本仍校验官方 v0.2.1 的大小与 SHA-256。旧引擎无法在 Skill 被强杀时接收新协议的通知。完整取消链只在匹配并校验过的新版组合上启用。不得跳过校验或混用测试包与正式安装目录。强杀进程后的孤儿回收由宿主环境负责。

本项目独立开发。文中产品名仅用于说明兼容性。
