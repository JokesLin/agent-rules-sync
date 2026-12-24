#!/usr/bin/env python3
"""Unit tests for agent-rules-sync.py using isolated temporary HOME directories."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parent.parent / "agent-rules-sync.py"

CONFLICT_ENV_KEYS = (
    "CODEX_HOME",
    "DSH_HOME",
    "AGENTS_HOME",
    "PI_CODING_AGENT_DIR",
    "AGY_APP_DATA_DIR",
    "OPENCODE_CONFIG_DIR",
    "OPENCODE_CONFIG",
    "OPENCODE_CONFIG_CONTENT",
    "AGENT_RULES_SOURCE",
    "AGENT_RULES_BACKUP_DIR",
)


class AgentRulesSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self.tmp.name).resolve()
        self.home = self.tmp_root / "home"
        self.home.mkdir()
        (self.home / ".claude").mkdir()
        (self.home / ".codex").mkdir()
        (self.home / ".gemini").mkdir()
        (self.home / ".gemini/config").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args, extra_env=None):
        env = os.environ.copy()
        for key in CONFLICT_ENV_KEYS:
            env.pop(key, None)
        env["HOME"] = str(self.home)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            env=env,
            text=True,
            capture_output=True,
        )

    def test_init_creates_source_and_refuses_overwrite(self):
        r1 = self.run_cli("--init")
        self.assertEqual(r1.returncode, 0, r1.stderr)
        src = self.home / ".config/agent-rules/AGENTS.md"
        self.assertTrue(src.is_file())
        r2 = self.run_cli("--init")
        self.assertNotEqual(r2.returncode, 0)

    def test_list_and_dry_run_make_no_writes(self):
        self.assertEqual(self.run_cli("--init").returncode, 0)
        rl = self.run_cli("--list", "--agent", "claude", "--agent", "gemini", "--agent", "antigravity")
        self.assertEqual(rl.returncode, 0, rl.stdout + rl.stderr)
        self.assertIn("claude", rl.stdout)
        self.assertIn("gemini", rl.stdout)
        self.assertIn("antigravity", rl.stdout)

        rd = self.run_cli("--dry-run", "--agent", "claude", "--agent", "codex")
        self.assertEqual(rd.returncode, 0, rd.stdout + rd.stderr)
        self.assertFalse((self.home / ".claude/CLAUDE.md").exists())
        self.assertFalse((self.home / ".codex/AGENTS.md").exists())

    def test_sync_check_and_local_appendix_preserved(self):
        self.assertEqual(self.run_cli("--init").returncode, 0)
        rs = self.run_cli("--agent", "claude", "--agent", "gemini", "--agent", "antigravity")
        self.assertEqual(rs.returncode, 0, rs.stdout + rs.stderr)

        claude_md = self.home / ".claude/CLAUDE.md"
        text = claude_md.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("<!-- agent-rules-sync:v1 "))

        # Check clean state
        rc = self.run_cli("--check", "--agent", "claude", "--agent", "gemini", "--agent", "antigravity")
        self.assertEqual(rc.returncode, 0, rc.stdout + rc.stderr)

        # Users can append notes below a standalone local marker without invalidating signature
        local_note = "\n<!-- agent-rules-sync:local -->\n- 仅 Claude 生效的额外规则\n"
        claude_md.write_text(text + local_note, encoding="utf-8")

        rc_local = self.run_cli("--check", "--agent", "claude")
        self.assertEqual(rc_local.returncode, 0, rc_local.stdout + rc_local.stderr)

        # Modify master source and re-sync without --adopt
        src = self.home / ".config/agent-rules/AGENTS.md"
        src.write_text(src.read_text(encoding="utf-8") + "\n## 新增章节\n- 测试同步\n", encoding="utf-8")

        rc_diff = self.run_cli("--check", "--agent", "claude")
        self.assertEqual(rc_diff.returncode, 1)

        rs2 = self.run_cli("--agent", "claude")
        self.assertEqual(rs2.returncode, 0, rs2.stdout + rs2.stderr)
        updated = claude_md.read_text(encoding="utf-8")
        self.assertIn("## 新增章节", updated)
        self.assertIn("仅 Claude 生效的额外规则", updated)

        # Editing text ABOVE the local marker must still be refused without --adopt
        tampered = updated.replace("## 新增章节", "## 手改标题", 1)
        claude_md.write_text(tampered, encoding="utf-8")
        r_refuse = self.run_cli("--agent", "claude")
        self.assertEqual(r_refuse.returncode, 2)
        self.assertEqual(claude_md.read_text(encoding="utf-8"), tampered)

    def test_hand_edited_refused_without_adopt_and_backed_up_with_adopt(self):
        self.assertEqual(self.run_cli("--init").returncode, 0)
        codex_md = self.home / ".codex/AGENTS.md"
        original = "# My custom hand-written Codex rules\n"
        codex_md.write_text(original, encoding="utf-8")

        r_refuse = self.run_cli("--agent", "codex")
        self.assertEqual(r_refuse.returncode, 2)
        self.assertEqual(codex_md.read_text(encoding="utf-8"), original)

        r_adopt = self.run_cli("--adopt", "--agent", "codex")
        self.assertEqual(r_adopt.returncode, 0, r_adopt.stdout + r_adopt.stderr)
        self.assertTrue(codex_md.read_text(encoding="utf-8").startswith("<!-- agent-rules-sync:v1 "))

        backup_dir = self.home / ".agent-rules-backup"
        backups = list(backup_dir.iterdir())
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), original)

    def test_symlink_and_protected_project_rejected(self):
        self.assertEqual(self.run_cli("--init").returncode, 0)
        outside = self.tmp_root / "outside.md"
        outside.write_text("do not touch\n", encoding="utf-8")
        (self.home / ".claude/CLAUDE.md").symlink_to(outside)

        r_sym = self.run_cli("--agent", "claude")
        self.assertEqual(r_sym.returncode, 2)
        self.assertIn("链接", r_sym.stdout + r_sym.stderr)
        self.assertEqual(outside.read_text(encoding="utf-8"), "do not touch\n")

        r_prot = self.run_cli("--agent", "project", str(self.home))
        self.assertEqual(r_prot.returncode, 2)
        self.assertIn("安全保护", r_prot.stdout + r_prot.stderr)


if __name__ == "__main__":
    unittest.main()
