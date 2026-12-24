# agent-rules-sync

> One master rules file, safely synced across Claude Code, Codex, Gemini CLI, OpenCode, Antigravity, DeepSeek Harness, and more — zero dependencies, automatic verified backups, and refuses to clobber hand-edited files.
>
> **一份规则文件，一条命令安全同步到多款 AI 编程助手。零第三方依赖、自动去重备份、防覆盖手写改动。**

---

## 解决什么痛点

同时用好几款 AI 助手（Claude Code、Codex、Gemini CLI、OpenCode、DeepSeek Harness……）时，每次改一点个人协作偏好、代码规范或沟通风格，都要挨个翻不同隐藏目录复制粘贴。

`agent-rules-sync` 让你只维护**一份**主规则文件（默认 `~/.config/agent-rules/AGENTS.md`），一条命令同步到本机已发现的所有 AI 工具入口，同时默认保护你手写过的现有规则不被静默覆盖。

---

## 3 分钟上手

需要 Python 3.9+（macOS / Linux 自带即可，无需 `pip install` 任何包）。

```bash
# 1. 下载脚本并加上执行权限
curl -fsSLO https://raw.githubusercontent.com/JokesLin/agent-rules-sync/main/agent-rules-sync.py
chmod +x agent-rules-sync.py

# 2. 生成一份默认主规则文件（不会覆盖已存在的文件）
python3 agent-rules-sync.py --init

# 3. 按你的习惯编辑 ~/.config/agent-rules/AGENTS.md

# 4. 先看看本机发现了哪些 AI 工具入口
python3 agent-rules-sync.py --list

# 5. 预览本次会改动哪些文件（不写入）
python3 agent-rules-sync.py --dry-run

# 6. 执行同步
python3 agent-rules-sync.py
```

如果某个工具的规则文件之前已经是你自己手写的，默认会**安全跳过并报错提示**，不会直接盖掉。确认要把它纳入统一管理时，加上 `--adopt`：

```bash
# 会先把旧文件完整备份到 ~/.agent-rules-backup，再写入受管副本
python3 agent-rules-sync.py --adopt --agent claude
```

---

## 支持的 AI 工具与默认规则路径

| `--agent` 名称 | 默认规则文件路径 | 探测条件（CLI / App） |
| --- | --- | --- |
| `claude` | `~/.claude/CLAUDE.md` | `claude` / `Claude.app` |
| `codex` | `~/.codex/AGENTS.md` | `codex` / `ChatGPT.app` |
| `gemini` | `~/.gemini/GEMINI.md` | `gemini` |
| `opencode` | `~/.config/opencode/AGENTS.md` | `opencode` / `OpenCode.app` |
| `antigravity` | `~/.gemini/config/AGENTS.md` | `agy` / `Antigravity.app` |
| `dsh` | `~/.dsh/AGENTS.md` | `dsh` / `DeepSeek Harness.app` |
| `pi` | `~/.pi/agent/AGENTS.md` | `pi` |
| `workbuddy` | `~/.workbuddy/AGENTS.md` | `workbuddy` / `WorkBuddy.app` |
| `doubao-desktop` | `~/Library/Application Support/Doubao/Default/.doubao/agent_mode/workspace/AGENTS.md` | `Doubao.app` |
| `doubao-cli` | `~/Library/Application Support/doubao_cli/agent_mode/*/workspace/AGENTS.md` | `doubao` |
| `project` | `<你传入的目录>/AGENTS.md` | 仅显式指定时处理 |

同步到单个或多个项目目录：

```bash
python3 agent-rules-sync.py --agent project /path/to/repo-a /path/to/repo-b
```

---

## 核心安全设计

1. **拒绝静默覆盖手写文件**：每个受管文件首行带有 `<!-- agent-rules-sync:v1 <sha256> -->` 指纹。一旦发现目标文件没有指纹、或者有人直接改了受管正文，默认立即停止并保留原文件；只有显式加上 `--adopt` 才会接管。
2. **先备份再写入（按内容去重）**：覆盖旧文件前会先备份到 `~/.agent-rules-backup`（可用 `--backup-dir` 修改），相同内容不重复堆积；备份写完还会回读校验。
3. **同目录原子替换 + 前后校验**：先写临时文件并 `fsync`，再核对源文件和目标文件未并发变化，最后通过 `os.replace` / `os.link` 原子落盘并二次校验内容。
4. **防软链接与系统目录误操作**：拒绝软链接、硬链接及超过 1 MB 的非常规文件；`--agent project` 拒绝 `$HOME`、`/System`、`/Library`、`/Applications` 及各工具配置目录。
5. **保留每个工具的独有补充**：如果你希望某个工具额外记住几条专属规则，把它们写在受管文件里的 `<!-- agent-rules-sync:local -->` 标记下方，后续每次同步都会完整保留这一段原文。
6. **冲突环境变量与覆盖文件提醒**：检测到 `CODEX_HOME`、`AGENTS_HOME` 等自定义路径环境变量，或同工具的 `.override.md` 覆盖文件时，会主动提示并停止，避免你改了半天却没生效。

---

## 常用参数与环境变量

| 参数 / 环境变量 | 说明 |
| --- | --- |
| `-s`, `--source PATH` | 指定主规则文件路径（也可用环境变量 `AGENT_RULES_SOURCE`） |
| `--backup-dir PATH` | 指定备份目录（也可用环境变量 `AGENT_RULES_BACKUP_DIR`） |
| `--agent NAME` | 只处理指定工具，可重复传入（如 `--agent claude --agent codex`） |
| `--init` | 在主规则路径生成一份开箱即用的示例文件（不会覆盖已有文件） |
| `--list` | 仅列出本机发现的 AI 工具入口，不写入 |
| `--check` | 仅检查各入口是否与主规则一致（有差异时返回退出码 `1`） |
| `--dry-run` | 预览待写入项，不做任何修改 |
| `--adopt` | 显式接管尚未受管或已被手改的文件（仍会先备份） |

---

## 说明

- 脚本与测试借助 AI 协作编写，经真机使用验证；纯标准库实现，无网络请求，不上传任何数据。
- 更多规则写法参考：[examples/AGENTS.example.md](./examples/AGENTS.example.md)。
- 本地运行测试：`python3 -m unittest discover -s tests -v`。

## License

[MIT](./LICENSE) © 2026 JokesLin
