# 验证记录 · Verification

历史测试基线为 Skill v0.1.1 · YiAn v0.2.0 · Linux amd64。下方云主机回传和性能数据沿用原始版本，最新本地复现命令使用 v0.1.2 和 v0.2.1。

## 实机回传

以下数据由测试者回传。外部测试使用 Skill v0.1.0 或独立浏览器 v0.2.0。v0.1.1 修正标准版的说明和安装流程，读取脚本、引擎和普通 Muse 适配内容与此前一致。每台主机各记录一次公开试读。

| 普通 Muse | 离线自检 | 公开试读 | 代理请求 / 总请求 | 工作进程峰值 |
| --- | ---: | ---: | ---: | ---: |
| 已有较早版本的浏览器 | 109 ms | 885 ms | 1 / 1 | 16,712 KiB |
| 首次安装 | 101 ms | 864 ms | 1 / 1 | 16,840 KiB |

两台主机均通过文件校验，使用配置了 Basic 认证的系统代理读取 example.com，返回 HTTP 200 且命中正文。自检耗时不含安装。公开试读包括 Python 启动和二进制校验，内存只统计易安工作进程。

两份报告均记录了未点名技能时选择 `yian_browser` 和新对话的离线校验。第二台还报告一次翻译任务没有工具调用。两组任务都由已有对话转达，且明确要求低内存和系统代理。新会话可能保留用户偏好。以上观察无法估计新用户首次触发率、普遍误触发率或主机重建后的可用性。独立验收脚本输出的 `discovery_tested=false` 只描述脚本自身的范围。

| 其他环境 | 验证内容 | 回传结果 |
| --- | --- | --- |
| Railway，Ubuntu x86_64 | v0.1.0 测试套件与两个公开页面 | 29 项均通过。静态页与按需 JS 页均命中预期正文 |
| Google Cloud Shell | 易安浏览器 v0.2.0，`gemini` 资源预设 | 修正正文断言后三页均通过，其中动态页执行 2 个脚本。未测试 Gemini 客户端调用 |

Two ordinary Muse users reported successful installation, proxy reads and skill selection in new conversations. The prompts were relayed by existing assistants and specified low memory and a system proxy. These reports do not establish how a first-time user’s agent will behave. The Cloud Shell run tested the browser CLI only.

## 客户端

以下检查使用隔离的临时用户目录，分别记录客户端发现、结构检查和引擎运行。检查过程中未登录模型服务或调用模型。见[各入口的证据范围](compatibility.md)。

| 工具 | 测试动作 | 观察结果 |
| --- | --- | --- |
| Codex CLI 0.180.0-alpha.5.1，Windows | 项目目录 `.agents/skills`，app-server `skills/list` | 发现 `yian-browser`，repo，enabled，0 个加载错误 |
| Gemini CLI 0.74.1，Windows 和 Ubuntu | 用户目录 `.agents/skills`，`gemini skills list --all` | `yian-browser [Enabled]` |
| Claude Code 2.1.358，Ubuntu | 在测试项目执行 `claude plugin validate .claude/skills` | Validation passed |
| Codex Skill Creator | 在标准目录执行 `quick_validate.py` | Skill is valid |
| 普通 Muse 适配器，Ubuntu | 临时 HOME 中检查两个元数据文件、安装目录、代理、脚本 | 模拟安装通过，未运行 Muse 客户端 |

## 本地资源采样

在 WSL 2 的 Ubuntu 24.04 中执行 `tests/measure.py`。每组启动五次独立的 Python 进程，文件系统缓存可能已热。测试站点是内存中的微型 HTML，由本地认证代理直接返回。动态页内嵌一条改写正文的脚本。所有页面均检查预期文字和读取模式。

| 程序和文件位置 | 任务 | 耗时中位数，整次 | 五轮最高采样 RSS |
| --- | --- | ---: | ---: |
| Linux 文件系统 | 1 页静态 | 70.3 ms | 44.0 MiB |
| Linux 文件系统 | 1 页静态后补 JS | 94.5 ms | 46.9 MiB |
| Linux 文件系统 | 20 页静态串行 | 269.4 ms | 44.7 MiB |
| WSL 挂载的 Windows 盘 | 1 页静态 | 285.2 ms | 39.7 MiB |
| WSL 挂载的 Windows 盘 | 1 页静态后补 JS | 403.9 ms | 41.9 MiB |
| WSL 挂载的 Windows 盘 | 20 页静态串行 | 2365.8 ms | 39.6 MiB |

耗时从启动脚本到进程结束，含校验二进制。采样器遍历 Linux `/proc`，累加 Python、易安调度器和工作进程的 VmRSS，每轮采样后等待约 2 ms。共享页可能重复计算，短峰值也可能漏采。测试站、代理和 Agent 客户端的内存不计入。以上数据只描述这组小页面，无法推断大型网页峰值、真实云主机性能或硬性内存上限。

## 公开网页抽查

同一 WSL 环境，经本机临时认证代理转发。使用随机测试凭据并检查输出，未保存真实账号信息。两项各跑一次，页面与网络会变化。

| 页面 | 判据 | 实际路径 | 整次耗时 | 易安工作进程峰值 |
| --- | --- | --- | ---: | ---: |
| [Example Domain](https://example.com/) | HTTP 200、标题为 Example Domain、正文含 documentation examples | 静态，1/1 请求经代理 | 774 ms | 16,516 KiB |
| [Quotes to Scrape](https://quotes.toscrape.com/js/) | HTTP 200、命中 Einstein、执行脚本 | 静态后补 JS，共 3/3 请求经代理，2 个脚本 | 3019 ms | 24,256 KiB |

最后一列取自引擎返回的 `worker_peak_kib`，不含调度器和 Python。另在空白临时用户目录，以认证代理下载正式浏览器，校验后安装普通 Muse 适配器，运行 `check_muse.py --public` 取得 200 并命中正文。未测主机重建、真实账号登录或付费平台。

## v0.1.2 本地复现

从完整源码根目录运行。先取得[浏览器压缩包](https://github.com/TheAxiomWriter/YiAn/releases/download/v0.2.1/yian-linux-amd64.tar.gz) 并核对哈希。测试使用受控本机代理与合成凭据，`tests/measure.py` 需要可读的 Linux `/proc`。安装包内没有开发测试文件。

```sh
export YIAN_ARCHIVE="$PWD/yian-linux-amd64.tar.gz"
echo "34ad77797957c3d14bcbf97b0c2bd69e2f5ad0c4fdbcf41e4d06196aeb38234c  $YIAN_ARCHIVE" | sha256sum -c -
python3 -I -B install.py engine --archive "$YIAN_ARCHIVE"
export YIAN_BIN="$HOME/.local/share/yian-skill/0.2.1/yian"
python3 -I -B tests/test_skill.py
python3 -I -B tests/measure.py
python3 -I -B scripts/package.py
(cd dist && sha256sum -c SHA256SUMS.txt)
```

测试覆盖校验失败、恢复安装、路径与输入限制、代理失败、CSS 和正文断言、JS 条件、截断、顺序、同站停止、重定向以及 ZIP 结构。受控站记录每次请求，直接检查被跳过的页没有到达测试站。GitHub [Linux CI](https://github.com/TheAxiomWriter/YiAn-Skill/actions/workflows/ci.yml) 先下载固定浏览器版本，再运行测试和打包。

Use the complete source tree and pinned Linux archive for local reproduction. The local fixture measures sampled process-tree RSS. Public page results use the engine's per-worker RSS. Keep the two measurements separate when comparing hosts.
