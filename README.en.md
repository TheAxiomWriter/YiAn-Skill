<p align="center"><img src="docs/banner.svg" alt="YiAn Skill" width="100%"></p>

# YiAn Browser Skill

[中文](README.md) · [Releases](https://github.com/TheAxiomWriter/YiAn-Skill/releases/latest) · [Changelog](CHANGELOG.md) · [Compatibility](docs/compatibility.md) · [Verification](docs/verification.md) · [Security](SECURITY.md)

Read supplied public URLs as text, Markdown or ordered JSONL. Use CSS selection, check for expected text and keep sources attached to each result. The skill reads one page at a time and starts with static HTML. A trusted page can receive one optional JavaScript attempt if the expected content is missing.

The Python 3.10+ standard library runner handles input validation, scheduling and result checks. [YiAn v0.2.0](https://github.com/TheAxiomWriter/YiAn/releases/tag/v0.2.0) handles HTTP, DOM parsing, extraction and JavaScript. No paid crawling API, account, service or Chromium installation is required by YiAn.

## Install on the execution host

Use Linux x86_64 with a writable, executable home directory. Review the files in [the setup ZIP](https://github.com/TheAxiomWriter/YiAn-Skill/releases/download/v0.1.1/yian-skill-setup.zip) or clone the release.

```sh
git clone --depth 1 --branch v0.1.1 https://github.com/TheAxiomWriter/YiAn-Skill.git
cd YiAn-Skill
python3 -I -B install.py codex --download
```

Replace `codex` with `claude` for Claude Code or `gemini` for Gemini CLI. Codex and Gemini CLI use `~/.agents/skills/yian-browser/`. Claude Code uses `~/.claude/skills/yian-browser/`. Restart the client and try `$yian-browser` in Codex or `/yian-browser` in Claude Code with a public URL. Check the actual tool trace.

`muse-code` and `grok-build` target the shared user directory and await client testing. The separate `muse` adapter uses `~/workspace/custom-skills/yian_browser/` and requires the system proxy. Two ordinary Muse installations reported successful reads through authenticated proxies. See [compatibility](docs/compatibility.md) and [test conditions](docs/verification.md) for scope and limitations.

- Use `--archive yian-linux-amd64.tar.gz` with a [local release](https://github.com/TheAxiomWriter/YiAn/releases/download/v0.2.0/yian-linux-amd64.tar.gz) for offline recovery. The archive and binary are SHA-256 pinned.
- Omit both source options to check an existing engine or set `YIAN_BIN` to its absolute path for both setup and use. `--skill-only` installs skill files without checking execution. The `engine` target provisions just the runtime for platforms where you upload [yian-browser.zip](https://github.com/TheAxiomWriter/YiAn-Skill/releases/download/v0.1.1/yian-browser.zip).
- Project installs are available with `--project /path/to/project` for Codex, Claude Code, Gemini CLI and Muse Code. The runtime stays in `~/.local/share/yian-skill/0.2.0/`, or `~/workspace/tools/yian-skill/0.2.0/` for ordinary Muse.
- To uninstall, back up and move only the selected skill directory. Keep the engine while other clients use it.

## Upgrade from v0.1.0

Run `python3 -I -B install.py codex --upgrade` from the new v0.1.1 setup directory. Use the original client and project scope. This offline command checks installed files and replaces only the unmodified standard `SKILL.md`. It stops on missing, edited or linked files. Open a new session afterwards. Ordinary Muse users can keep their existing installation. The Muse ZIP, engine and reader script are unchanged.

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

[Reader reference](skills/yian-browser/references/usage.md) · [Tests and packaging](docs/verification.md) · [Engine dependencies](https://github.com/TheAxiomWriter/YiAn/blob/v0.2.0/DEPENDENCIES.md) · [MIT](LICENSE)

This independent project uses product names to describe compatibility.
