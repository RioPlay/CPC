#!/usr/bin/env python3
# Copyright 2026 RioPlay
# SPDX-License-Identifier: MIT
"""Compare and --diff regressions: capsule-local, local-capsule, capsule-capsule."""
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("cpc", ROOT / "bin/cpc.py")
cpc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cpc)


class CompareTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cpc-compare-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.orig = self.root / "Project"
        (self.orig / "docs").mkdir(parents=True)
        (self.orig / "docs" / "brief.md").write_text("# Brief\nLine 1\nLine 2\n", encoding="utf-8", newline="\n")
        (self.orig / "keep_local.txt").write_text("only local\n", encoding="utf-8", newline="\n")
        (self.orig / "image.bin").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x01\x02")

        self.edited = self.root / "Project-edited"
        (self.edited / "docs").mkdir(parents=True)
        (self.edited / "docs" / "brief.md").write_text("# Brief\nLine 1\nLine 2 updated by AI\n", encoding="utf-8", newline="\n")
        (self.edited / "docs" / "SUMMARY.md").write_text("# Executive Summary\nCompleted.\n", encoding="utf-8", newline="\n")
        (self.edited / "image.bin").write_bytes(b"\x89PNG\r\n\x1a\n\x00\xff\xfe\xfd")

        self.cap_orig = self.root / "Project-v1.cpc.md"
        self.cap_returned = self.root / "Project-v2.cpc.md"
        self.assertEqual(self.cli("p", self.orig, "-o", self.cap_orig)[0], 0)
        self.assertEqual(self.cli("p", self.edited, "-o", self.cap_returned)[0], 0)

    def cli(self, *args):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            code = cpc.main(list(map(str, args)))
        return code, out.getvalue(), err.getvalue()

    def test_capsule_vs_local_and_local_vs_capsule_have_unambiguous_labels_and_diff(self):
        # Capsule first, local second
        code, out, err = self.cli("c", self.cap_returned, self.orig)
        self.assertEqual(code, 1, err)
        self.assertIn("ONLY_IN_CAPSULE\tProject-edited/docs/SUMMARY.md", out)
        self.assertIn("ONLY_IN_LOCAL\tProject-edited/keep_local.txt", out)
        self.assertIn("CHANGED\tProject-edited/docs/brief.md", out)
        self.assertNotIn("REMOVED\t", out)

        # Natural before -> after order (local first, returned capsule second) with --diff
        code, out, err = self.cli("c", self.orig, self.cap_returned, "--diff")
        self.assertEqual(code, 1, err)
        self.assertIn("ONLY_IN_CAPSULE\tProject/docs/SUMMARY.md", out)
        self.assertIn("ONLY_IN_LOCAL\tProject/keep_local.txt", out)
        self.assertIn("CHANGED\tProject/docs/brief.md", out)
        self.assertIn("-Line 2\n", out)
        self.assertIn("+Line 2 updated by AI\n", out)
        self.assertIn("+# Executive Summary\n", out)
        self.assertIn("Binary or large file differs: Project/image.bin", out)

    def test_capsule_vs_capsule_compare_and_diff(self):
        code, out, err = self.cli("c", self.cap_orig, self.cap_returned, "--diff")
        self.assertEqual(code, 1, err)
        self.assertIn("ADDED\tProject/docs/SUMMARY.md", out)
        self.assertIn("REMOVED\tProject/keep_local.txt", out)
        self.assertIn("CHANGED\tProject/docs/brief.md", out)
        self.assertIn("+Line 2 updated by AI\n", out)
        self.assertIn("Binary or large file differs: Project/image.bin", out)

        # Identical capsules report CPC EQUAL with exit 0.
        code, out, err = self.cli("c", self.cap_orig, self.cap_orig)
        self.assertEqual(code, 0, err)
        self.assertIn("CPC EQUAL", out)

    def test_force_included_file_compares_equal_on_untouched_tree(self):
        (self.orig / ".cpcignore").write_text("ignored.txt\n", encoding="utf-8")
        (self.orig / "ignored.txt").write_text("explicitly included\n", encoding="utf-8")
        cap = self.root / "Included.cpc.md"
        code, _, err = self.cli("p", self.orig, "-o", cap, "--include", "ignored.txt")
        self.assertEqual(code, 0, err)
        code, out, err = self.cli("c", cap, self.orig)
        self.assertEqual(code, 0, err)
        self.assertIn("CPC EQUAL", out)

    def test_compare_supports_mini_repacked_capsule_and_rejects_under_strict(self):
        boot = self.root / "Boot.cpc.md"
        self.assertEqual(self.cli("p", self.orig, "-o", boot, "-B")[0], 0)
        text = boot.read_text(encoding="utf-8")
        mini_src = re.search(r"```python\n(.*?)\n```", text, flags=re.DOTALL).group(1)
        mini = self.root / "cpc_mini.py"
        mini.write_text(mini_src, encoding="utf-8")
        mini_cap = self.root / "MiniReturned.cpc.md"
        r = subprocess.run([sys.executable, "-I", str(mini), "p", str(self.edited), str(mini_cap)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

        # Mini-repacked capsule passes strict verify and compare cleanly with ZERO warnings!
        code, out, err = self.cli("v", mini_cap, "--strict")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        self.assertIn("CPC PASS", out)

        code, out, err = self.cli("c", self.orig, mini_cap, "--diff")
        self.assertEqual(code, 1)
        self.assertEqual(err, "")
        self.assertIn("ONLY_IN_CAPSULE\tProject/docs/SUMMARY.md", out)
        self.assertNotIn("CHANGED\tProject\n", out)
        self.assertIn("+Line 2 updated by AI\n", out)

        # CLI --strict stays unpack/verify-only.
        code, _, err = self.cli("c", self.orig, mini_cap, "--strict")
        self.assertEqual(code, 2)
        self.assertIn("STRICT_OPTION", err)

    def test_compare_validation_errors(self):
        code, _, err = self.cli("c", self.orig, self.edited)
        self.assertEqual(code, 2)
        self.assertIn("COMPARE_NEEDS_CAPSULE", err)

        code, _, err = self.cli("v", self.cap_orig, "--diff")
        self.assertEqual(code, 2)
        self.assertIn("DIFF_OPTION", err)


if __name__ == "__main__":
    unittest.main()
