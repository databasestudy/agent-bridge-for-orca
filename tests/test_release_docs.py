"""Check what a recipient can actually find in a source-only distribution."""

import hashlib
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ReleaseDocs(unittest.TestCase):
    def test_reporter_has_a_private_route_and_a_no_details_fallback(self):
        page = (ROOT / "SECURITY.md").read_text("utf8")
        for marker in (
            "Security",
            "Advisories",
            "Report a vulnerability",
            "仅请求私密联系渠道",
            "禁止",
            "通知",
        ):
            self.assertIn(marker, page)

    def test_each_source_zip_has_an_explicit_receiver_check(self):
        guide = (ROOT / "docs/release.md").read_text("utf8")
        checks = re.findall(r"~~~powershell\n(.*?)~~~", guide, re.DOTALL)
        for name in ("orca-agent-bridge-source.zip", "orca-agent-bridge-public-source.zip"):
            blocks = [s for s in checks if f"'{name}'" in s]
            self.assertEqual(len(blocks), 1, name)
            block = blocks[0]
            self.assertEqual(block.count("Join-Path"), 1)
            self.assertIn("Read-Host", block)
            self.assertIn("Get-FileHash -LiteralPath $zip -Algorithm SHA256 -ErrorAction Stop", block)
            self.assertIn("if ($actual -ne $expected) { throw", block)
            self.assertNotIn("Expand-Archive", block)

    def test_core_markdown_links_are_closed_over_the_archive(self):
        import posixpath
        from urllib.parse import unquote

        names = set((ROOT / "scripts/source-files.txt").read_text("utf8").splitlines())
        for name in sorted(names):
            if not name.endswith(".md"):
                continue
            for link in re.findall(r"\]\(([^() ]+)\)", (ROOT / name).read_text("utf8")):
                path = unquote(link.partition("#")[0])
                if not path or path.startswith(("https://", "http://")):
                    continue
                target = posixpath.normpath(posixpath.join(posixpath.dirname(name), path))
                self.assertTrue(
                    target in names or any(n.startswith(target + "/") for n in names), (name, link)
                )

    def test_license_reachable_from_home_page(self):
        readme = (ROOT / "README.md").read_text("utf8")
        self.assertIn("[MIT](LICENSE)", readme)
        self.assertNotIn("未指定公开分发许可证", readme)
        text = (ROOT / "LICENSE").read_text("utf8")
        self.assertIn("Copyright (c) 2026 databasestudy and contributors", text)
        # GitHub MIT template with the approved copyright line and one final LF.
        self.assertEqual(
            hashlib.sha256(text.encode()).hexdigest(),
            "f0f52baf4d55a2811db5b027965a173ea9c447fbf23059b6206c031e42f34533",
        )

    def test_maintainers_and_users_have_working_entry_points(self):
        readme = (ROOT / "README.md").read_text("utf8")
        for path, markers in (
            ("CONTRIBUTING.md", ("verify_ci.py offline", "verify_ci.py integration", "MIT", "SECURITY.md")),
            ("SECURITY.md", ("Report a vulnerability", "凭据", "公开", "备份")),
            ("CHANGELOG.md", ("未发布", "observe", "Windows x64")),
            ("docs/release.md", ("Windows x64", "SHA-256", "Python", "Codex", "Antigravity", "Orca")),
        ):
            with self.subTest(page=path):
                self.assertIn(f"]({path})", readme)
                page = (ROOT / path).read_text("utf8")
                for marker in markers:
                    self.assertIn(marker, page)

    def test_issue_templates_request_reproduction_without_private_logs(self):
        for name in ("bug_report", "feature_request"):
            with self.subTest(name=name):
                path = ROOT / ".github/ISSUE_TEMPLATE" / (name + ".md")
                self.assertTrue(path.is_file(), "Missing issue template " + name)
                start, header, body = path.read_text("utf8").split("---", 2)
                self.assertFalse(start)
                self.assertIn("name:", header)
                self.assertIn("about:", header)
                self.assertIn("SECURITY.md", body)
                self.assertIn("脱敏", body)
                self.assertIn("预期", body)

    def test_public_instructions_do_not_require_internal_history(self):
        paths = [ROOT / "README.md", ROOT / "benchmarks/README.md"]
        paths += [p for p in (ROOT / "docs").glob("*.md") if p.name != "candidate-0.2.md"]
        for page in paths:
            for link in re.findall(r"\]\(([^()]+)\)", page.read_text("utf8")):
                name = link.split("#")[0].rsplit("/", 1)[-1]
                with self.subTest(page=page.name, name=name):
                    self.assertNotIn(name, {"TODO.md", "HANDOVER.md", "candidate-0.2.md"})

    def test_archive_guide_checks_before_use_and_verifies_fresh_build(self):
        guide = (ROOT / "docs/release.md").read_text("utf8")
        self.assertIn("Get-FileHash -LiteralPath $zip -Algorithm SHA256", guide)
        self.assertIn("if ($actual -ne $expected)", guide)
        self.assertIn("scripts/source-files.txt", guide)
        for mode in ("build", "verify"):
            self.assertIn(f'python -I -B -X utf8 scripts/source_archive.py {mode} "$out"', guide)
        self.assertIn("orca-agent-bridge-source.zip.sha256", guide)
        self.assertNotIn("Expand-Archive -Force", guide)

    def test_release_guidance_separates_approved_paths_from_archive_bytes(self):
        guide = (ROOT / "docs/release.md").read_text("utf8")
        for marker in (
            "REVIEWED_LIST_SHA256",
            "Get-FileHash -LiteralPath scripts/source-files.txt",
            "source_sha256",
            "预编译",
            "真实 ACP",
        ):
            self.assertIn(marker, guide)
        for path in ("docs/quickstart.md", "docs/quickstart.en.md"):
            self.assertIn("](release.md)", (ROOT / path).read_text("utf8"))
