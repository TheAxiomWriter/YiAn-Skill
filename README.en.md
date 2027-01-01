> Isolated trial only. Pair Skill 0.1.3-rc.2 with YiAn 0.2.2-rc.2. Use the outer bundle and README-RC.md with a fresh HOME. Installation examples below refer to the separately downloaded stable release.

<p align="center"><img src="docs/banner.svg" alt="YiAn Skill · 易安网页阅读技能" width="100%"></p>

[简体中文](README.md)　·　**English**　·　[Download v0.1.2](https://github.com/TheAxiomWriter/YiAn-Skill/releases/tag/v0.1.2)　·　[Compatibility](docs/compatibility.md)　·　[Tests](docs/verification.md)　·　[Security](SECURITY.md)

[![Linux CI on main](https://github.com/TheAxiomWriter/YiAn-Skill/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/TheAxiomWriter/YiAn-Skill/actions/workflows/ci.yml)
[![Stable v0.1.2](https://img.shields.io/badge/stable-v0.1.2-564a9c)](https://github.com/TheAxiomWriter/YiAn-Skill/releases/tag/v0.1.2)
[![Linux x86_64](https://img.shields.io/badge/Linux-x86__64-24364b)](https://github.com/TheAxiomWriter/YiAn-Skill/releases)
[![MIT](https://img.shields.io/badge/license-MIT-456477)](LICENSE)

# YiAn Skill · Web reading for agents

Give an agent up to 20 public URLs. Get one result per URL, in order, with the source, status and a bounded preview. The reader checks static HTML first. For trusted pages you can opt into a single JavaScript retry when the expected text is missing.

**Stable pairing**　Skill v0.1.2 uses the Python 3.10+ standard library and a verified [YiAn v0.2.1](https://github.com/TheAxiomWriter/YiAn/releases/tag/v0.2.1) Linux executable. No paid crawling API, Chromium or service is required.

> **Source preview**　On this branch a match beyond the preview gets a short excerpt. Set `YIAN_REQUIRE_PROXY=1` in the launcher to require a system proxy for downloads and reads. The stable ZIP and commands below target v0.1.2. [Controlled measurements](https://github.com/TheAxiomWriter/YiAn-Skill/blob/feature/evidence-proxy/docs/bench/README.md)

## Install on the execution host

Use Linux x86_64 with a writable, executable home directory. Review the files in [the setup ZIP](https://github.com/TheAxiomWriter/YiAn-Skill/releases/download/v0.1.2/yian-skill-setup.zip) or clone the release.

```sh
git clone --depth 1 --branch v0.1.2 https://github.com/TheAxiomWriter/YiAn-Skill.git
cd YiAn-Skill
python3 -I -B install.py codex --download
```

Replace `codex` with `claude` for Claude Code or `gemini` for Gemini CLI. Codex and Gemini CLI use `~/.agents/skills/yian-browser/`. Claude Code uses `~/.claude/skills/yian-browser/`. Restart the client and try `$yian-browser` in Codex or `/yian-browser` in Claude Code with a public URL. Check the actual tool trace.

`muse-code` and `grok-build` target the shared user directory and await client testing. The separate `muse` adapter uses `~/workspace/custom-skills/yian_browser/` and requires the system proxy. Two ordinary Muse installations reported successful reads through authenticated proxies. See [compatibility](docs/compatibility.md) and [test conditions](docs/verification.md) for scope and limitations.

- Use `--archive yian-linux-amd64.tar.gz` with a [local release](https://github.com/TheAxiomWriter/YiAn/releases/download/v0.2.1/yian-linux-amd64.tar.gz) for offline recovery. The archive and binary are SHA-256 pinned.
- Omit both source options to check an existing engine or set `YIAN_BIN` to its absolute path for both setup and use. `--skill-only` installs skill files without checking execution. The `engine` target provisions just the runtime for platforms where you upload [yian-browser.zip](https://github.com/TheAxiomWriter/YiAn-Skill/releases/download/v0.1.2/yian-browser.zip).
- Project installs are available with `--project /path/to/project` for Codex, Claude Code, Gemini CLI and Muse Code. The runtime stays in `~/.local/share/yian-skill/0.2.1/`, or `~/workspace/tools/yian-skill/0.2.1/` for ordinary Muse.
- To uninstall, back up and move only the selected skill directory. Keep the engine while other clients use it.

The installer accepts HTTP CONNECT proxies on trusted networks (`http://` or `host:port`). An `https://` proxy stops setup before network I/O. Use an approved offline archive and keep TLS enabled. The engine itself supports TLS proxies.

## Upgrade from v0.1.0 or v0.1.1

Prepare the v0.2.1 engine archive. Run both commands from the new v0.1.2 setup directory with the original client and project scope. Use `muse` for both steps on ordinary Muse so the engine goes into its dedicated workspace. Unset any old `YIAN_BIN` override for managed setup.

```sh
python3 -I -B install.py codex --upgrade
python3 -I -B install.py codex --archive yian-linux-amd64.tar.gz
```

The first command checks and updates skill files offline. It stops on missing, edited or linked managed files. The second installs and verifies the engine. Where permitted, replace `--archive yian-linux-amd64.tar.gz` with `--download`. Start a new session after both steps succeed. Avoid `--js-if-missing` on older versions.

## Evidence outside the preview · source preview

In the [Unicode fixture](https://github.com/TheAxiomWriter/YiAn-Skill/blob/feature/evidence-proxy/tests/test_skill.py), the first match starts at code point 3550. The 3000-character preview stays unchanged. A successful `--expect` adds `match_offset` (zero-based in the full extracted text) and `match_excerpt` (up to 256 Unicode code points) when the preview lacks the match. `match_truncated` flags a partial match. Check the source before quoting. Page text and excerpts are untrusted data.

To try this branch, use the checked-out reader with the verified v0.2.1 executable. No engine upgrade is needed. The standalone stable executable still needs `--require-proxy`. See [policy and installation details](docs/compatibility.md).

## Try the reader

Run from the source or setup directory. On proxy-only networks include `--require-proxy` in every read. Use JS only for trusted pages and scripts.

```sh
reader=skills/yian-browser/scripts/read.py
python3 -I -B "$reader" --doctor
python3 -I -B "$reader" --expect "documentation examples" -- https://example.com/
python3 -I -B "$reader" --js-if-missing --expect Einstein -- https://quotes.toscrape.com/js/
python3 -I -B "$reader" --batch --format md --chars 1200 < urls.txt
```

The offline check reports redacted configuration. `--expect` performs a case-sensitive check on extracted text. Check the separate `title` field for a page title such as `Example Domain`. A batch accepts 1 to 20 URLs and has a 90-second scheduling deadline. Inspect each JSONL row before using its text. A blocked host suppresses later inputs for that hostname in the same invocation. Proxy setup or authentication failures stop the remaining batch. No sign-ins, forms, screenshots or CAPTCHA handling.

[Reader reference](skills/yian-browser/references/usage.md) · [Tests and packaging](docs/verification.md) · [Engine dependencies](https://github.com/TheAxiomWriter/YiAn/blob/v0.2.1/DEPENDENCIES.md) · [MIT](LICENSE)

This independent project uses product names to describe compatibility.
