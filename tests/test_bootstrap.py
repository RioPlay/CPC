#!/usr/bin/env python3
# Copyright 2026 RioPlay
# SPDX-License-Identifier: MIT
"""Self-bootstrapping capsule tests: cold sandbox unpack, edit, and self-reprovisioning."""
import base64
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import importlib.util
import io
import lzma
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("cpc", ROOT / "bin/cpc.py")
cpc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cpc)


def extract_mini_script(capsule_path):
    text = Path(capsule_path).read_text(encoding="utf-8")
    match = re.search(r"```python\n(.*?)\n```", text, flags=re.DOTALL)
    if not match:
        raise AssertionError("No embedded python block found in bootstrapped capsule")
    return match.group(1)


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cpc-bootstrap-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "Project"
        (self.source / "docs").mkdir(parents=True)
        (self.source / "docs" / "brief.md").write_bytes(b"# Brief\r\nPlease summarize.\r\n")
        (self.source / "data.json").write_text('{"ok": true}\n', encoding="utf-8")
        # Include a filename containing a 64-hex hash to ensure it never confuses outer-hash parsing.
        (self.source / ("a" * 64 + ".txt")).write_text("hash-named file\n", encoding="utf-8")

    def cli(self, *args):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            code = cpc.main(list(map(str, args)))
        return code, out.getvalue(), err.getvalue()

    def test_bootstrap_pack_strict_verify_and_autodetect(self):
        cap = self.root / "Project.cpc.md"
        code, out, err = self.cli("p", self.source, "-o", cap, "-B", "--note", "Q4 review")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        self.assertIn("CPC PASS", out)

        text = cap.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("<!-- CPC-BOOTSTRAP v1 -->\n"))
        self.assertIn("> Note: Q4 review", text)
        self.assertIn("Project/docs/brief.md", text)
        # Preamble overhead stays compact (~6-7 KB vs ~98 KB full CLI handoff).
        preamble_bytes = text.split("<CPC>", 1)[0].encode("utf-8")
        self.assertLess(len(preamble_bytes), 8000)

        code, out, err = self.cli("v", cap, "--strict")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        self.assertIn("CPC PASS", out)
        self.assertIn("integrity=verified", out)
        self.assertIn("metadata=verified", out)

        info = cpc.inspect_capsule(str(cap))
        self.assertTrue(info["bootstrapped"])
        self.assertTrue(info["header_valid"])
        self.assertEqual(info["integrity"], "verified")

        # Renamed to generic .md is still auto-detected as a capsule.
        generic = self.root / "handoff.md"
        generic.write_bytes(cap.read_bytes())
        self.assertTrue(cpc.is_capsule(str(generic)))

    def test_cold_sandbox_roundtrip_and_self_reprovisioning(self):
        cap = self.root / "Project.cpc.md"
        code, _, err = self.cli("p", self.source, "-o", cap, "--bootstrap")
        self.assertEqual(code, 0, err)

        # Sandbox 1: only the capsule file, no access to bin/cpc.py.
        sb1 = self.root / "sandbox1"
        sb1.mkdir()
        mini1 = sb1 / "cpc_mini.py"
        mini1.write_text(extract_mini_script(cap), encoding="utf-8")

        r = subprocess.run([sys.executable, "-I", str(mini1), "v", str(cap)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("CPC OK verified", r.stdout)

        r = subprocess.run([sys.executable, "-I", str(mini1), "l", str(cap)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Project/docs/brief.md", r.stdout)

        work1 = sb1 / "work"
        r = subprocess.run([sys.executable, "-I", str(mini1), "u", str(cap), str(work1)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((work1 / "Project" / "docs" / "brief.md").read_bytes(),
                         b"# Brief\r\nPlease summarize.\r\n")
        # Metadata directory .cpc must not be extracted into user workspace.
        self.assertFalse((work1 / ".cpc").exists())

        # Edit existing file and add completed work.
        (work1 / "Project" / "docs" / "SUMMARY.md").write_text("# Summary\nDone.\n", encoding="utf-8")
        (work1 / "Project" / "data.json").write_text('{"ok": true, "reviewed": true}\n', encoding="utf-8")

        returned = sb1 / "Project-returned.cpc.md"
        r = subprocess.run([sys.executable, "-I", str(mini1), "p",
                            str(work1 / "Project"), str(returned), "--note", "Completed by AI"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("CPC OK packed", r.stdout)

        # Full bin/cpc.py strictly verifies and unpacks the returned capsule with zero warnings.
        code, out, err = self.cli("v", returned, "--strict")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        self.assertIn("CPC PASS", out)
        self.assertIn("integrity=verified", out)
        restored = self.root / "restored-local"
        code, _, err = self.cli("u", returned, "-o", restored)
        self.assertEqual(code, 0, err)
        self.assertEqual((restored / "Project-returned" / "docs" / "SUMMARY.md").read_text(encoding="utf-8"),
                         "# Summary\nDone.\n")
        self.assertEqual((restored / "Project-returned" / "data.json").read_text(encoding="utf-8"),
                         '{"ok": true, "reviewed": true}\n')

        # Sandbox 2: prove self-reprovisioning by extracting cpc_mini.py FROM the returned capsule.
        sb2 = self.root / "sandbox2"
        sb2.mkdir()
        mini2 = sb2 / "cpc_mini.py"
        mini2.write_text(extract_mini_script(returned), encoding="utf-8")
        work2 = sb2 / "work2"
        r = subprocess.run([sys.executable, "-I", str(mini2), "u", str(returned), str(work2)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((work2 / "Project" / "docs" / "SUMMARY.md").read_text(encoding="utf-8"),
                         "# Summary\nDone.\n")

    def test_mini_tool_rejects_unsafe_inputs_and_existing_dest(self):
        cap = self.root / "Project.cpc.md"
        self.assertEqual(self.cli("p", self.source, "-o", cap, "-B")[0], 0)
        mini = self.root / "cpc_mini.py"
        mini.write_text(extract_mini_script(cap), encoding="utf-8")

        # Existing destination refused without --force.
        existing = self.root / "exists"
        existing.mkdir()
        r = subprocess.run([sys.executable, "-I", str(mini), "u", str(cap), str(existing)],
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("DEST_EXISTS", r.stderr)

        # Traversal payload rejected.
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w") as tf:
            tf.addfile(tarfile.TarInfo("../escape.txt"), io.BytesIO(b"bad"))
        xz = lzma.compress(raw.getvalue(), format=lzma.FORMAT_XZ)
        bad_cap = self.root / "bad.cpc.md"
        bad_cap.write_text(
            f"#CPC|1|b64>xz>tar|{hashlib.sha256(xz).hexdigest()}\n<CPC>\n"
            f"{base64.b64encode(xz).decode()}\n</CPC>\n",
            encoding="utf-8",
        )
        r = subprocess.run([sys.executable, "-I", str(mini), "u", str(bad_cap), str(self.root / "bad-out")],
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("UNSAFE_PATH", r.stderr)
        self.assertFalse((self.root / "bad-out").exists())

        # Hash mismatch rejected.
        tampered = self.root / "tampered.cpc.md"
        tampered.write_text(
            f"#CPC|1|b64>xz>tar|{'0' * 64}\n<CPC>\n{base64.b64encode(xz).decode()}\n</CPC>\n",
            encoding="utf-8",
        )
        r = subprocess.run([sys.executable, "-I", str(mini), "u", str(tampered), str(self.root / "t-out")],
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("HASH_MISMATCH", r.stderr)

    def test_bootstrap_option_validation_and_bare_default(self):
        bare = self.root / "bare.cpc.md"
        self.assertEqual(self.cli("p", self.source, "-o", bare)[0], 0)
        self.assertTrue(bare.read_bytes().startswith(b"#CPC|1|b64>xz>tar|"))

        code, _, err = self.cli("p", self.source, "-o", self.root / "x.cpc.md", "--note", "oops")
        self.assertEqual(code, 2)
        self.assertIn("NOTE_OPTION", err)

        code, _, err = self.cli("v", bare, "--bootstrap")
        self.assertEqual(code, 2)
        self.assertIn("BOOTSTRAP_OPTION", err)

    def test_extract_missing_member_never_creates_or_wipes_destination(self):
        cap = self.root / "Project.cpc.md"
        self.assertEqual(self.cli("p", self.source, "-o", cap)[0], 0)
        missing_out = self.root / "no-such-out"
        code, _, err = self.cli("x", cap, "Project/does-not-exist.md", "-o", missing_out)
        self.assertEqual(code, 2)
        self.assertIn("MEMBER_NOT_FOUND", err)
        self.assertFalse(missing_out.exists())

        existing = self.root / "keep-me"
        existing.mkdir()
        (existing / "precious.txt").write_text("do not wipe", encoding="utf-8")
        code, _, err = self.cli("x", cap, "Project/does-not-exist.md", "-o", existing, "-f")
        self.assertEqual(code, 2)
        self.assertIn("MEMBER_NOT_FOUND", err)
        self.assertEqual((existing / "precious.txt").read_text(encoding="utf-8"), "do not wipe")

    def test_rename_root_preserves_force_included_files(self):
        (self.source / ".cpcignore").write_text("secret.txt\n", encoding="utf-8")
        (self.source / "secret.txt").write_text("included explicitly\n", encoding="utf-8")
        cap = self.root / "Project.cpc.md"
        code, _, err = self.cli("p", self.source, "-o", cap, "--include", "secret.txt")
        self.assertEqual(code, 0, err)
        renamed = self.root / "Renamed.cpc.md"
        code, _, err = self.cli("n", cap, "Renamed", "-o", renamed)
        self.assertEqual(code, 0, err)
        info = cpc.full_verify(str(renamed), strict=True)
        self.assertIn("Renamed/secret.txt", info["manifest"])
        self.assertEqual(info["state"]["profile"], "chat")

    def test_mismatch_refuses_overwrite_and_unverified_metadata_is_not_pass(self):
        cap = self.root / "Project.cpc.md"
        self.assertEqual(self.cli("p", self.source, "-o", cap)[0], 0)
        raw = cap.read_text(encoding="utf-8")
        header, rest = raw.split("\n", 1)
        mismatched = self.root / "Mismatched.cpc.md"
        mismatched.write_text(f"#CPC|1|b64>xz>tar|{'0' * 64}\n{rest}", encoding="utf-8")

        existing = self.root / "Mismatched"
        existing.mkdir()
        (existing / "keep.txt").write_text("original", encoding="utf-8")
        code, _, err = self.cli("u", mismatched, "-o", self.root, "-f")
        self.assertEqual(code, 2)
        self.assertIn("HASH_MISMATCH", err)
        self.assertEqual((existing / "keep.txt").read_text(encoding="utf-8"), "original")

        # Clean plain TAR without .cpc/ passes with zero warnings; corrupt .cpc/ must not print CPC PASS.
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            ti = tarfile.TarInfo("Solo/hello.txt")
            data = b"hello\n"
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
            bad_m = tarfile.TarInfo(".cpc/manifest")
            bad_b = b"not valid manifest\n"
            bad_m.size = len(bad_b)
            tf.addfile(bad_m, io.BytesIO(bad_b))
        xz = lzma.compress(buf.getvalue(), format=lzma.FORMAT_XZ)
        bad_meta = self.root / "BadMeta.cpc.md"
        bad_meta.write_text(
            f"#CPC|1|b64>xz>tar|{hashlib.sha256(xz).hexdigest()}\n<CPC>\n"
            f"{base64.b64encode(xz).decode()}\n</CPC>\n",
            encoding="utf-8",
        )
        code, out, _ = self.cli("v", bad_meta)
        self.assertEqual(code, 0)
        self.assertIn("CPC RESTORABLE", out)
        self.assertNotIn("CPC PASS", out)
        code, out, _ = self.cli("u", bad_meta, "-o", self.root / "badmeta-out")
        self.assertEqual(code, 0)
        self.assertIn("RESTORED", out)
        self.assertNotIn("CPC PASS", out)

    def test_unicode_line_separator_filename_in_manifest(self):
        weird = self.source / "note\u2028line.txt"
        weird.write_text("unicode separator filename\n", encoding="utf-8")
        cap = self.root / "Weird.cpc.md"
        code, _, err = self.cli("p", self.source, "-o", cap)
        self.assertEqual(code, 0, err)
        info = cpc.full_verify(str(cap), strict=True)
        self.assertIn("Project/note\u2028line.txt", info["manifest"])
        # Sidecar state round-trip must also handle U+2028 without splitting JSON lines.
        restored = self.root / "weird-out"
        code, _, err = self.cli("u", cap, "-o", restored, "--state")
        self.assertEqual(code, 0, err)
        repacked = self.root / "Weird-repacked.cpc.md"
        code, _, err = self.cli("r", restored / "Weird", "-o", repacked)
        self.assertEqual(code, 0, err)
        info2 = cpc.full_verify(str(repacked), strict=True)
        self.assertIn("Weird/note\u2028line.txt", info2["manifest"])

    def test_report_warns_on_secret_like_files_and_pack_dest_exists_has_hint(self):
        (self.source / ".env").write_text("API_KEY=demo\n", encoding="utf-8")
        cap = self.root / "Secrets.cpc.md"
        code, out, err = self.cli("p", self.source, "-o", cap, "--report")
        self.assertEqual(code, 0, err)
        self.assertIn("Warning: secret-like filenames included:", out)
        self.assertIn(".env", out)

        code, _, err = self.cli("p", self.source, "-o", cap)
        self.assertEqual(code, 2)
        self.assertIn("DEST_EXISTS", err)
        self.assertIn("-b (backup) / -f (replace)", err)


if __name__ == "__main__":
    unittest.main()
