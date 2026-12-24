#!/usr/bin/env python3
"""Sync a single master AGENTS.md rules file safely across multiple AI coding assistants.

Zero third-party dependencies (Python 3.9+ standard library only).
"""

import argparse
import datetime
import hashlib
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import sys
import tempfile

HOME = Path.home()
APP_SUPPORT = HOME / "Library/Application Support"
DEFAULT_SOURCE = Path(
    os.environ.get("AGENT_RULES_SOURCE", str(HOME / ".config/agent-rules/AGENTS.md"))
).expanduser()
DEFAULT_BACKUP_DIR = Path(
    os.environ.get("AGENT_RULES_BACKUP_DIR", str(HOME / ".agent-rules-backup"))
).expanduser()

MAX_FILE_BYTES = 1024 * 1024
SIGNATURE_PREFIX = "<!-- agent-rules-sync:v1 "
SIGNATURE_RE = re.compile(rb"<!-- agent-rules-sync:v1 ([0-9a-f]{64}) -->")
LOCAL_MARKER = b"<!-- agent-rules-sync:local -->"
LOCAL_MARKER_LINE_RE = re.compile(rb"(?m)^<!-- agent-rules-sync:local -->[ \t]*$")

AGENT_NAMES = (
    "claude",
    "codex",
    "gemini",
    "opencode",
    "antigravity",
    "dsh",
    "pi",
    "workbuddy",
    "doubao-desktop",
    "doubao-cli",
    "project",
)

STARTER_TEMPLATE = """# 通用 AI 协作规则

> 这是你的主规则文件。修改本文件后运行 `python3 agent-rules-sync.py`，即可安全同步到本机其他 AI 助手。

## 一、沟通风格
- 默认使用简洁、直接的中文回答；技术名词首次出现时顺手解释清楚。
- 先给结论和可执行步骤，再补充必要背景或取舍。
- 遇到信息不足且会明显影响结果的问题时，先问 1～2 个关键问题，不要瞎猜。

## 二、做事与改动原则
- 尽量做最小且完整的改动，不顺手重排无关代码或文件。
- 涉及删除、覆盖或对外发布时，先确认影响范围并保留备份。
- 给出完成结论前，先做基本校验（运行测试、检查语法或核对结果）。

## 三、工具专属补充说明
如需为某个工具保留单独的补充规则，请直接写在该工具规则文件里的
`<!-- agent-rules-sync:local -->` 标记下方，后续同步会自动保留。
"""


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ensure_abs_clean(path: Path) -> Path:
    return Path(os.path.abspath(str(path.expanduser())))


def read_regular(p: Path):
    """Read a regular, non-symlink, single-link file within size limit; return None if missing."""
    if p.is_symlink() or p.resolve(strict=False) != p:
        raise ValueError("链接或非规范路径，保留原状")
    try:
        info = p.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_FILE_BYTES:
        raise ValueError("非常规文件、硬链接或体积超过 1 MB，已跳过")
    return p.read_bytes()


def backup_file(vault: Path, p: Path, data: bytes, tag: str) -> bool:
    """Save a deduplicated, verified backup before overwriting an existing file."""
    if vault.is_symlink() or vault.resolve(strict=False) != vault:
        raise ValueError("备份目录是软链接或非规范路径")
    vault.mkdir(mode=0o700, parents=True, exist_ok=True)
    for existing in vault.iterdir():
        try:
            if (
                not existing.is_symlink()
                and existing.is_file()
                and existing.stat().st_size == len(data)
                and existing.read_bytes() == data
            ):
                return False
        except OSError:
            continue
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    dest = vault / f"{stamp}_{tag}_{p.name}"
    with dest.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    if read_regular(dest) != data:
        raise ValueError("备份回读校验失败")
    return True


def atomic_write(p: Path, old_bytes, new_bytes: bytes, src: Path, src_bytes: bytes) -> None:
    """Atomically write new_bytes into p in the same directory with TOCTOU checks."""
    with tempfile.NamedTemporaryFile(dir=p.parent, prefix=".agent-rules-sync-", delete=False) as f:
        tmp = Path(f.name)
        try:
            if old_bytes is not None:
                os.fchmod(f.fileno(), stat.S_IMODE(p.stat().st_mode) & 0o666)
            f.write(new_bytes)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            if read_regular(src) != src_bytes or read_regular(p) != old_bytes:
                raise ValueError("写入前源文件或目标文件发生变化，已取消")
            if old_bytes is None:
                os.link(tmp, p)
            else:
                os.replace(tmp, p)
        finally:
            tmp.unlink(missing_ok=True)
    if read_regular(p) != new_bytes:
        raise ValueError("写入后校验失败")


def extract_local_appendix(old_bytes: bytes) -> bytes:
    match = LOCAL_MARKER_LINE_RE.search(old_bytes)
    if not match:
        return b""
    return old_bytes[match.start():]


def managed_portion(body: bytes) -> bytes:
    match = LOCAL_MARKER_LINE_RE.search(body)
    part = body[: match.start()] if match else body
    return part.rstrip(b"\n")


def is_managed_valid(old_bytes: bytes) -> bool:
    first_nl = old_bytes.find(b"\n")
    if first_nl == -1:
        return False
    header = old_bytes[:first_nl]
    body = old_bytes[first_nl + 1 :]
    match = SIGNATURE_RE.fullmatch(header)
    if not match:
        return False
    return digest(managed_portion(body)).encode("ascii") == match.group(1)


def render_target(tag: str, target: Path, old_bytes, src: Path, src_bytes: bytes, adopt: bool) -> bytes:
    local_extra = b""
    if old_bytes is not None:
        if is_managed_valid(old_bytes):
            local_extra = extract_local_appendix(old_bytes)
        elif adopt:
            local_extra = extract_local_appendix(old_bytes)
        else:
            raise ValueError("检测到未受管的手写文件或独立改动，已保留原状（如需接管请加 --adopt）")

    cmd_parts = ["python3", "agent-rules-sync.py"]
    if tag == "project":
        cmd_parts.extend(["--agent", "project", str(target.parent)])
    sync_cmd = " ".join(shlex.quote(part) for part in cmd_parts)

    header_note = (
        f"> 请只修改主规则文件 `{src}`，然后运行 `{sync_cmd}` 同步；"
        f"需要为本工具保留的独有说明请放在 `{LOCAL_MARKER.decode()}` 标记下方。\n\n"
    ).encode("utf-8")

    body = header_note + src_bytes
    if not body.endswith(b"\n"):
        body += b"\n"
    if local_extra:
        body += b"\n" + local_extra
        if not body.endswith(b"\n"):
            body += b"\n"

    return f"{SIGNATURE_PREFIX}{digest(managed_portion(body))} -->\n".encode("ascii") + body


def discover_targets(home: Path, projects):
    app_support = home / "Library/Application Support"
    doubao_desktop = app_support / "Doubao/Default/.doubao/agent_mode/workspace/AGENTS.md"
    doubao_cli_root = app_support / "doubao_cli/agent_mode"

    table = [
        ("claude", home / ".claude/CLAUDE.md", "claude", "Claude"),
        ("codex", home / ".codex/AGENTS.md", "codex", "ChatGPT"),
        ("gemini", home / ".gemini/GEMINI.md", "gemini", None),
        ("opencode", home / ".config/opencode/AGENTS.md", "opencode", "OpenCode"),
        ("antigravity", home / ".gemini/config/AGENTS.md", "agy", "Antigravity"),
        ("dsh", home / ".dsh/AGENTS.md", "dsh", "DeepSeek Harness"),
        ("pi", home / ".pi/agent/AGENTS.md", "pi", None),
        ("workbuddy", home / ".workbuddy/AGENTS.md", "workbuddy", "WorkBuddy"),
        ("doubao-desktop", doubao_desktop, None, "Doubao"),
    ]
    for tag, target, cli_name, app_name in table:
        installed = bool(
            (cli_name and shutil.which(cli_name))
            or (app_name and Path("/Applications", app_name + ".app").exists())
        )
        yield tag, ensure_abs_clean(target), installed

    doubao_workspaces = (
        sorted(q for q in doubao_cli_root.glob("*/workspace") if q.is_dir())
        if doubao_cli_root.is_dir()
        else []
    )
    doubao_installed = bool(shutil.which("doubao"))
    if doubao_workspaces:
        for ws in doubao_workspaces:
            yield "doubao-cli", ensure_abs_clean(ws / "AGENTS.md"), doubao_installed
    else:
        yield "doubao-cli", None, doubao_installed

    seen_projects = []
    for raw in projects:
        proj_dir = ensure_abs_clean(Path(raw))
        if proj_dir not in seen_projects:
            seen_projects.append(proj_dir)
            yield "project", ensure_abs_clean(proj_dir / "AGENTS.md"), True


def protect_project(home: Path, vault: Path, target: Path) -> None:
    d = target.parent
    protected = [
        Path("/System"),
        Path("/Library"),
        Path("/Applications"),
        home / "Library",
        home / ".config",
        home / ".claude",
        home / ".codex",
        home / ".gemini",
        home / ".dsh",
        home / ".pi",
        home / ".workbuddy",
        home / ".agents",
        vault,
    ]
    if (
        d == home
        or d in home.parents
        or any(ch in str(d) for ch in "\n\r`")
        or any(d == p or p in d.parents for p in protected)
    ):
        raise ValueError("出于安全保护，不接受该目录作为 --agent project 目标")


def find_conflicts(home: Path, tag: str):
    override_files = {
        "codex": [".codex/AGENTS.override.md"],
        "dsh": [".agents/AGENTS.md"],
        "pi": [".pi/agent/AGENTS.override.md"],
        "workbuddy": [
            ".workbuddy/CODEBUDDY.md",
            ".workbuddy/WORKBUDDY.md",
            ".codebuddy/CODEBUDDY.md",
        ],
    }
    for rel in override_files.get(tag, []):
        if os.path.lexists(home / rel):
            yield rel

    override_envs = {
        "codex": ["CODEX_HOME"],
        "dsh": ["DSH_HOME", "AGENTS_HOME"],
        "pi": ["PI_CODING_AGENT_DIR"],
        "antigravity": ["AGY_APP_DATA_DIR"],
        "opencode": ["OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG", "OPENCODE_CONFIG_CONTENT"],
    }
    for var in override_envs.get(tag, []):
        if os.environ.get(var):
            yield var


def init_source(src: Path) -> int:
    if os.path.lexists(src):
        print(f"主规则文件已存在，未覆盖：{src}", file=sys.stderr)
        return 1
    src.parent.mkdir(parents=True, exist_ok=True)
    with src.open("xb") as f:
        f.write(STARTER_TEMPLATE.encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    print(f"已创建主规则文件：{src}")
    print("编辑完成后，可先运行 `python3 agent-rules-sync.py --list` 和 `--dry-run` 预览。")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-rules-sync.py",
        description="将一份主规则文件安全同步到多款 AI 编程助手（零依赖、自动备份、防覆盖）。",
    )
    parser.add_argument(
        "-s",
        "--source",
        default=str(DEFAULT_SOURCE),
        help="主规则文件路径（默认 ~/.config/agent-rules/AGENTS.md 或 AGENT_RULES_SOURCE）",
    )
    parser.add_argument(
        "--backup-dir",
        default=str(DEFAULT_BACKUP_DIR),
        help="备份目录（默认 ~/.agent-rules-backup 或 AGENT_RULES_BACKUP_DIR）",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--init", action="store_true", help="创建示例主规则文件（不覆盖已有文件）")
    mode.add_argument("--list", action="store_true", help="仅列出发现的规则入口")
    mode.add_argument("--check", action="store_true", help="仅比对差异，有差异返回退出码 1")
    mode.add_argument("--dry-run", action="store_true", help="预览本次会修改的文件，不实际写入")
    parser.add_argument(
        "--adopt",
        action="store_true",
        help="显式接管未受管或已被手改的目标文件（覆盖前仍会完整备份）",
    )
    parser.add_argument(
        "--agent",
        choices=AGENT_NAMES,
        action="append",
        help="仅处理指定的工具，可重复传入",
    )
    parser.add_argument("projects", nargs="*", help="配合 --agent project 使用的项目目录")
    return parser


def main(argv=None) -> int:
    os.umask(0o077)
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.projects and args.agent and "project" not in args.agent:
        parser.error("传入项目目录时请包含 --agent project")
    if args.agent and "project" in args.agent and not args.projects:
        parser.error("使用 --agent project 时请至少提供一个项目目录")

    home = ensure_abs_clean(Path.home())
    src = ensure_abs_clean(Path(args.source))
    vault = ensure_abs_clean(Path(args.backup_dir))

    if args.init:
        return init_source(src)

    src_bytes = read_regular(src)
    if not src_bytes or not src_bytes.strip():
        raise ValueError(f"主规则文件不存在或为空：{src}（可先运行 --init 生成示例）")
    if LOCAL_MARKER_LINE_RE.search(src_bytes):
        raise ValueError(f"主规则文件不应包含保留标记 {LOCAL_MARKER.decode()}")

    failures = 0
    changes = 0
    total = 0
    saved = 0
    plan = []
    expected = {}

    selected_agents = set(args.agent) if args.agent else None

    for tag, target, installed in discover_targets(home, args.projects):
        if selected_agents and tag not in selected_agents:
            continue
        label = tag if target is None else f"{tag} ({target})"
        if target is None or not target.parent.is_dir():
            if installed or selected_agents or tag == "project":
                failures += 1
                print(f"[需检查] {label}: 未发现规则目录")
            continue

        total += 1
        if args.list:
            status = "检测到程序与目录" if installed else "检测到目录"
            print(f"[入口] {label}: {status}")
            continue

        try:
            if tag == "project":
                protect_project(home, vault, target)
            issues = list(find_conflicts(home, tag))
            if issues:
                raise ValueError("存在冲突覆盖文件或环境变量: " + ", ".join(issues))

            old_bytes = read_regular(target)
            if target == src:
                new_bytes = src_bytes
            else:
                new_bytes = render_target(tag, target, old_bytes, src, src_bytes, adopt=args.adopt)

            if target in expected:
                raise ValueError("重复的目标路径")
            expected[target] = new_bytes

            if old_bytes != new_bytes:
                changes += 1
                plan.append((tag, target, old_bytes, new_bytes))
                state = "新建" if old_bytes is None else "待更新"
            else:
                state = "一致"
            print(f"[{state}] {label}")
        except (ValueError, OSError, RuntimeError) as exc:
            failures += 1
            msg = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            print(f"[跳过] {label}: {msg}")

    if args.list:
        return 2 if failures else 0

    if args.check or args.dry_run or failures:
        print(f"汇总：检查入口 {total}，待改动 {changes}，异常/跳过 {failures}。未写入任何文件。")
        if failures:
            return 2
        return 1 if (args.check and changes > 0) else 0

    if not plan:
        print(f"汇总：检查入口 {total}，全部已与主规则一致。")
        return 0

    for tag, target, old_bytes, _ in plan:
        if old_bytes is not None:
            saved += int(backup_file(vault, target, old_bytes, tag))
    print(f"备份完成：新增 {saved} 份去重备份，目录 {vault}")

    if read_regular(src) != src_bytes or any(read_regular(t) != old for _, t, old, _ in plan):
        raise ValueError("写入前检测到源文件或目标文件发生变化，已中止")

    for tag, target, old_bytes, new_bytes in plan:
        atomic_write(target, old_bytes, new_bytes, src, src_bytes)
        print(f"[已同步] {tag} ({target})")

    if read_regular(src) != src_bytes or any(read_regular(t) != new for t, new in expected.items()):
        raise ValueError("写入后整体校验未通过")

    print(f"完成：检查入口 {total}，实际更新 {changes}。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"已停止：{exc}", file=sys.stderr)
        sys.exit(2)
