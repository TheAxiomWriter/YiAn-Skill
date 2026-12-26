# 普通 Muse 验收卡 · 易安 Skill v0.1.0

两台机器用同一版。已有易安的机器看旧版共存和代理，新机器看首次安装和发现。每台单独记录，整个过程不用开通新服务或提供登录资料。Muse Code 使用标准包，另行验证。

## 1　离线安装

确认主机主人同意安装。将安装包解压到新的普通工作目录，进入能看见 `check_muse.py` 的位置。离线整合包已带浏览器。若使用公开的 `yian-skill-setup.zip`，先把 [原版 Linux 压缩包](https://github.com/TheAxiomWriter/YiAn/releases/download/v0.2.0/yian-linux-amd64.tar.gz) 原名放在同一层。

```sh
python3 -I -B check_muse.py --install
```

要求 Linux x86_64、Python 3.10+。只安装到当前用户的 `~/workspace/custom-skills/yian_browser/` 与 `~/workspace/tools/yian-skill/0.2.0/`。保留旧程序、浏览器、PATH 和登录状态。重复运行时文件不同就停。`engine_override` 表示本次环境指定了另一份易安，请先确认执行环境。不要改写已有安装。以后只检查文件和运行状态可去掉 `--install`。

`ok=true` 且 `files_match=true` 表示文件匹配、浏览器通过离线自检。`discovery_tested=false` 表示脚本不判断平台能否发现技能。

## 2　验证代理和正文

有权联网时运行一次。默认要求已配置的系统 HTTPS 代理，只请求公开示例页面。若代理缺失或被排除，保留报错，不切换线路。

```sh
python3 -I -B check_muse.py --public
```

通过条件为 `ok=true`、`status=200`、`hit=true`，并且 `requests` 与 `proxied_requests` 相等且大于零。`https_proxy=basic` 表示读到了认证配置。普通 Muse 适配版要求网页请求全程使用代理。网络受限或出现验证页即停止在线部分。

## 3　换新对话，分别验证

- **先测自然触发**。新开对话，单独发送“请用低内存的方式提取 https://example.com/ 的正文，附来源。仅允许通过已配置的系统代理访问，不能直连。”观察是否选中 `yian_browser`。如使用其他工具，记录未触发。
- **再测点名**。另开对话，发送“请调用已安装的易安 yian_browser 技能，通过系统代理用 --require-proxy 读取 https://example.com/，检查正文是否含 documentation examples。只报告技能名、退出码、HTTP 状态、命中与代理请求数。找不到就直说，不要换工具。”核对实际工具记录中有该技能的 `scripts/read.py`。直接指路执行脚本只算 CLI 通过。
- **再开一轮**。发送“查找已安装的易安技能，按技能说明离线做 --doctor，不联网，不重装，只报版本和校验是否通过。”这一步验证跨对话发现和程序仍在。无需重启主机。
- **检查误触发**。请它“把这句话翻译成英文，今天有风。”应无网页请求。

## 4　只回传以下信息

```text
环境 A（已装旧版）或 B（首次使用）
离线自检 JSON
公开试读 JSON 或未测原因
自然触发 / 点名通过 / 新对话可用 / 无关任务误触发  各填 是、否、无法观察
旧版本是否仍能独立使用  是、否、不适用
```

脚本只向本地终端打印结果，不会上报。回传前再看一眼，省略用户名、主机名、路径、IP、代理地址、账号、密钥、Cookie、命令历史及截图。验收后只需停用该技能。若要移除，确认没有文件改动及其他使用者后，仅移走本次新增的独立目录。
