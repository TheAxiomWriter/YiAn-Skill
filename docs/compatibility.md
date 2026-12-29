# 客户端与执行环境 · Compatibility

[中文首页](../README.md) · [English](../README.en.md) · [测试记录](verification.md)

技能能否被发现、能否启动 Linux 程序、能否读到正文、换对话后还能否使用，需要分别验证。下表仅列已有证据。各平台名称可点开查看对应的产品文档。

A discovery check confirms that the client lists the skill. A validator checks structure. Linux reader tests and field reports are listed separately. The two Muse reports came from existing assistants and do not predict how often a new account will select the skill. The client observations below are historical. See the [verification record](verification.md) for versions and environments.

| 执行入口 | 安装或使用方式 | 历史证据与待测项 |
| --- | --- | --- |
| [Codex](https://learn.chatgpt.com/docs/build-skills) | `codex`，项目或用户级 `.agents/skills` | CLI 发现项目技能并标为启用 · Listed |
| [Claude Code](https://code.claude.com/docs/en/skills) | `claude`，`.claude/skills` | 官方 CLI 检查技能目录通过 · Validated |
| [Gemini CLI](https://geminicli.com/docs/cli/skills/) | `gemini`，`.agents/skills` | CLI 列出用户技能且已启用 · Listed |
| 普通 Muse | `muse`，专用元数据与安装目录 | 两台主机回传认证代理、未点名选用和新对话自检成功，见[条件与限制](verification.md) · Two user reports |
| [Muse Code](https://dev.meta.ai/docs/muse-code/extending) | `muse-code`，标准目录 | 按文档适配 · Pending |
| [Grok Build 终端](https://docs.grok.com/build/features/skills-plugins-marketplaces) 和 [Agents Window](https://docs.grok.com/build/agents-window/skills) | `grok-build`，两个本地入口共用 `~/.agents/skills/` | 按文档适配 · Pending |
| [Grok Bot](https://docs.grok.com/grok-bot/skills-routines-and-automations) | 在实际执行环境先验证工作流，再按需保存到私有技能库 | 无固定目录假设 · Pending |
| [Claude 网页版](https://support.claude.com/en/articles/12512198-how-to-create-custom-skills) 和 [Claude Duet](https://support.claude.com/en/articles/17631495-get-started-with-claude-duet) | 上传标准 ZIP，分别检查账号可见性与云机执行能力 | 程序执行与出网待测 · Pending |
| [Manus Agent](https://help.manus.im/en/articles/14753565-how-to-share-and-use-skills-in-manus) 和 [Cloud Computer](https://help.manus.im/en/articles/15392128-how-to-set-up-and-access-your-cloud-computer) | 优先上传标准 ZIP，在所选执行环境单独验证程序 | 沙箱和持久主机均待测 · Pending |
| [ChatGPT Dot](https://learn.chatgpt.com/docs/dots/computers-and-apps) | 区分已连接电脑和自有云机，可先验证 CLI | 技能发现与跨会话复用待测 · Pending |

## 选择分发文件

Linux x86_64 执行端要求 Python 3.10+ 和固定摘要的 YiAn 0.2.1。Windows、macOS 客户端的发现或上传结果只适用于对应客户端。请在实际执行主机上运行 `--doctor` 检查引擎和代理策略。该命令不联网，无法证明站点可访问。标准版和普通 Muse 版均可用 `--upgrade` 离线更新未经修改的 0.1.0、0.1.1 或 0.1.2 技能文件。引擎需另行核对。

管理员可以在执行进程环境设置 `YIAN_REQUIRE_PROXY=1`，强制 Skill 读取和安装器下载使用系统代理。未设置、空值或 `0` 保留原有 CLI 与普通 Muse 限制，其余值会触发配置错误。Skill 会主动向 YiAn 0.2.1 传递 `--require-proxy`，单独运行这个版本的引擎时仍需显式传入该参数。代理应自行限制解析后的出站地址。该环境设置无法代替主机网络管控。

- `yian-browser.zip` 包含一个顶层 `yian-browser/`，内部有唯一的 `SKILL.md`、脚本、参考说明和 Codex 展示信息。此布局也符合 [Manus 上传接口](https://open.manus.im/docs/v2/skill.upload) 的目录深度约束。此多平台源码仓库的根目录没有 `SKILL.md`，在 Manus 中优先上传标准 ZIP。平台 UI 和 API 需各自验收。
- `yian_browser-muse.zip` 包含一个顶层 `yian_browser/`，内含普通 Muse 使用的 `skill.yaml` 与无 frontmatter 的说明。目录名保持原样。平台可使用 `muse.skill_search` 检索，查到名称之后还要验证命令执行。[双机验收卡](muse-test.md)
- `yian-skill-setup.zip` 包含安装器、文档与上述两种技能源文件。解压到空目录后运行 `install.py`。三个 ZIP 均不含浏览器本体。只给支持执行程序的平台安装引擎。

## 各入口的边界

- **Claude**　Claude Code 的校验结果只覆盖被检查目录。网页与 Duet 能否看到技能、允许执行 ELF、允许目标域名出网需分别核查。在其他浏览器里选用 Claude 模型也需单独验证。
- **Grok**　Build 的终端项目可使用 `.grok/skills/`，Agents Window 项目可使用 `.cursor/skills/`。本地共享目录不会替用户配置远程环境。在 Grok Bot 中，先完成经授权的单页读取。如需保存，可让 Bot 保存“检查固定版本的易安，仅读取指定的公开 URL，返回正文与来源，遇拒绝或验证即停，禁止迁移登录态”。不要配置自动化。
- **Manus**　分别确认个人技能库和项目技能库。切换沙箱或连接云电脑后重新运行 `--doctor`。账号中有技能时，执行主机仍可能缺浏览器。
- **Gemini**　[Gemini Apps](https://support.google.com/gemini/answer/18977944?hl=en) 与 [Gemini in Chrome](https://developer.chrome.com/blog/skills-in-gemini-in-chrome) 使用各自的技能机制。此处仅验证 Gemini CLI 的发现能力。
- **系统与资源**　Windows 和 macOS 客户端须有实际获准的 Linux x86_64 执行环境。WSL 里的用户目录和 Windows 目录可能不同。`muse`、`gemini`、`dot` 只选择易安的资源预设，无法创建宿主权限或为客户端注册技能。

For uploads, choose `yian-browser.zip` for a standard skill or `yian_browser-muse.zip` for the ordinary Muse custom skill layout. Use the setup archive separately on the machine that will actually execute the reader. Verify the real tool trace, connectivity and a fresh conversation before reporting support.
