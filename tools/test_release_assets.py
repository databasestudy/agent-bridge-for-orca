"""Black-box tests of the offline release kit. No remote, installer or running host required."""

import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = [sys.executable, "-I", "-S", "-B", "-X", "utf8"]
PORTABLE = "orca-agent-bridge-1.1.1-win-x64"
MANIFEST = "release-manifest.json"
SUMMARY = "verification-summary.json"
SUMS = "SHA256SUMS.txt"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def snapshot(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir()}


class Release(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.out = self.temp / "候选 assets"
        self.src = json.loads(subprocess.check_output([*PY, "tools/public_source.py", "check"], cwd=ROOT))
        self.pin = self.src["source_sha256"]

    def run_tool(self, op, *extra, output=None, code=0, pin=None, root=ROOT, env=None):
        proc = subprocess.run(
            [
                *PY,
                "tools/release_assets.py",
                op,
                output or self.out,
                "--source-sha256",
                pin or self.pin,
                *extra,
            ],
            cwd=root,
            env=env,
            capture_output=True,
        )
        self.assertEqual(proc.returncode, code, (proc.stdout, proc.stderr))
        self.assertNotIn(str(ROOT).encode(), proc.stdout)
        result = json.loads(proc.stdout)
        self.assertEqual(result["status"], "blocked" if code else "ok")
        return result

    def test_export_contains_the_release_verifier_and_its_tests(self):
        src = self.temp / "src"
        subprocess.check_output([*PY, "tools/public_source.py", "export", src], cwd=ROOT)
        for name in ("tools/release_assets.py", "tools/test_release_assets.py"):
            self.assertTrue((src / name).is_file(), name)
            self.assertEqual((src / name).read_bytes(), (ROOT / name).read_bytes())

    def test_portable_zip_is_a_standalone_copy_of_the_checked_cli(self):
        self.run_tool("build")
        files = snapshot(self.out)
        (tgz,) = [k for k in files if k.endswith(".tgz")]
        self.assertEqual(tgz, "orca-agent-bridge-1.1.1-" + sha(files[tgz])[:12] + ".tgz")
        with tarfile.open(fileobj=io.BytesIO(files[tgz]), mode="r:gz") as t:
            payload = {e.name.removeprefix("package/"): t.extractfile(e).read() for e in t}
        with zipfile.ZipFile(io.BytesIO(files[PORTABLE + ".zip"])) as z:
            self.assertEqual(z.namelist(), [PORTABLE + "/" + k for k in sorted(payload)])
            self.assertIsNone(z.testzip())
            self.assertEqual({k: z.read(PORTABLE + "/" + k) for k in payload}, payload)
        self.assertEqual(len(payload), 37)
        self.assertEqual(payload["Bridge.cmd"], (ROOT / "maintenance/Bridge.cmd").read_bytes())
        self.assertTrue(json.loads(payload["package.json"])["private"])
        self.assertEqual(sha(payload["orca-agent-bridge-source.zip"]), self.src["legacy_zip_sha256"])
        self.assertNotIn("online_gate.py", payload)
        self.assertNotIn("binding.json", payload)

    def test_release_metadata_and_both_source_scopes(self):
        info = self.run_tool("build")
        files = snapshot(self.out)
        self.assertEqual(len(files), 7)
        self.assertEqual(info["manifest_sha256"], sha(files[MANIFEST]))
        body = json.loads(files[MANIFEST])
        self.assertEqual(body["repository"], "databasestudy/agent-bridge-for-orca")
        self.assertEqual(body["source_sha256"], self.pin)
        self.assertEqual(body["components"], dict(cli="1.1.1", base="1.1.0", route="1.1.0", plugin="0.1.0"))
        self.assertFalse(body["automaticUpdate"])
        self.assertEqual(body["defaultPolicy"], "observe")
        self.assertIsNone(body["commit"])
        self.assertEqual(body["tag"], "v1.1.1")
        self.assertEqual(body["stage"], "candidate")
        self.assertEqual(body["platform"], "windows-x64")
        self.assertEqual(json.loads(files[SUMMARY])["profiles"], {})
        self.assertEqual(json.loads(files[SUMMARY])["live"], "not_run")
        self.assertEqual(
            body["assets"],
            {n: {"sha256": sha(v), "bytes": len(v)} for n, v in files.items() if n not in (MANIFEST, SUMS)},
        )
        self.assertEqual(
            files[SUMS], "".join(f"{sha(files[n])}  {n}\n" for n in sorted(files) if n != SUMS).encode()
        )
        for scope, manifest in [
            ("public-source", "tools/public-files.txt"),
            ("source", "scripts/source-files.txt"),
        ]:
            names = (ROOT / manifest).read_text().splitlines()
            with zipfile.ZipFile(io.BytesIO(files[f"orca-agent-bridge-{scope}.zip"])) as z:
                self.assertEqual(z.namelist(), ["orca-agent-bridge/" + n for n in names])
                for n in names:
                    self.assertEqual(z.read("orca-agent-bridge/" + n), (ROOT / n).read_bytes())

    def test_reproducible_without_git_or_dist(self):
        self.run_tool("build")
        second = self.temp / "second"
        src = self.temp / "copy"
        subprocess.check_output([*PY, "tools/public_source.py", "export", src], cwd=ROOT)
        (src / "ignored.log").write_bytes(b"unlisted")
        self.run_tool("build", root=src, output=second)
        self.assertEqual(snapshot(self.out), snapshot(second))
        self.run_tool("verify", output=second)

    def test_refuse_wrong_source_and_existing_destination(self):
        self.run_tool("build", pin="0" * 64, code=1)
        self.assertFalse(self.out.exists())
        self.out.mkdir()
        (self.out / "keep").write_bytes(b"safe")
        self.run_tool("build", code=1)
        self.assertEqual(snapshot(self.out), {"keep": b"safe"})
        self.run_tool("build", output=self.out / ".." / "elsewhere", code=1)
        self.assertFalse((self.temp / "elsewhere").exists())

    def test_rebuilt_checksums_cannot_hide_changed_version_or_payload(self):
        self.run_tool("build")
        for changed in (MANIFEST, PORTABLE + ".zip"):
            data = snapshot(self.out)
            if changed == MANIFEST:
                obj = json.loads(data[MANIFEST])
                obj["components"]["base"] = "1.1.1"
                (self.out / MANIFEST).write_text(json.dumps(obj), encoding="utf8")
            else:
                with zipfile.ZipFile(self.out / changed, "a") as z:
                    z.writestr("../escape", b"changed")
                obj = json.loads(data[MANIFEST])
                blob = (self.out / changed).read_bytes()
                obj["assets"][changed] = dict(sha256=sha(blob), bytes=len(blob))
                (self.out / MANIFEST).write_text(json.dumps(obj), encoding="utf8")
            current = snapshot(self.out)
            (self.out / SUMS).write_bytes(
                "".join(f"{sha(current[n])}  {n}\n" for n in sorted(current) if n != SUMS).encode()
            )
            self.run_tool("verify", code=1)
            self.assertFalse((self.temp / "escape").exists())
            for name, value in data.items():
                (self.out / name).write_bytes(value)

    def test_missing_and_extra_assets_are_rejected(self):
        self.run_tool("build")
        (self.out / "extra").mkdir()
        self.run_tool("verify", code=1)
        (self.out / "extra").rmdir()
        (self.out / SUMMARY).unlink()
        self.run_tool("verify", code=1)

    def evidence(self):
        folder = self.temp / "receipts"
        folder.mkdir()
        for profile in ("offline", "integration"):
            groups = {
                "offline": ("lint", "format", "base", "package"),
                "integration": ("plugin_source", "plugin_installed", "windows"),
            }
            checks = {
                key: dict(status="not_run", exit_code=None, reason="not_selected")
                for keys in groups.values()
                for key in keys
            }
            checks["live"] = dict(status="not_run", exit_code=None, reason="requires_authorization")
            for key in groups[profile]:
                checks[key] = dict(status="passed", exit_code=0)
            suite = "base" if profile == "offline" else "windows"
            checks[suite]["tests"] = dict(
                run=2,
                passed=2,
                package_passed=int(profile == "integration"),
                skipped=0,
                errors=0,
                failures=0,
                expected_failures=0,
            )
            if profile == "integration":
                checks["plugin_installed"].update(skills=1, hooks=1)
                checks["plugin_source"].update(skills=3, hooks=1)
            body = dict(
                schema=1,
                profile=profile,
                source_sha256=self.pin,
                exit_code=0,
                checks=checks,
                platform=dict(system="Windows", machine="AMD64"),
                versions={"python": "3.12.7"},
                private_debug="do-not-export",
            )
            (folder / (profile + ".json")).write_text(json.dumps(body), encoding="utf8")
        return folder

    def test_bind_both_reports_and_emit_only_selected_fields(self):
        reports = self.evidence()
        self.run_tool("build", "--reports", reports)
        summary = json.loads((self.out / SUMMARY).read_bytes())
        self.assertEqual(summary["profiles"]["offline"]["passed"], 2)
        self.assertEqual(summary["profiles"]["integration"]["package_passed"], 1)
        self.assertNotIn("do-not-export", json.dumps(summary))
        self.assertEqual(summary["live"], "not_run")
        self.run_tool("verify", "--reports", reports)
        self.run_tool("verify", code=1)

    def test_fail_closed_for_missing_stale_or_unearned_evidence(self):
        reports = self.evidence()
        path = reports / "integration.json"
        original = path.read_bytes()
        for keys, value in (
            (["source_sha256"], "1" * 64),
            (["profile"], "offline"),
            (["exit_code"], 1),
            (["checks", "windows", "tests", "run"], True),
            (["checks", "windows", "tests", "skipped"], 1),
            (["checks", "windows", "tests", "package_passed"], 0),
            (["checks", "plugin_source", "skills"], 1),
            (["checks", "plugin_installed", "status"], "not_run"),
            (["checks", "live", "status"], "passed"),
        ):
            with self.subTest(keys=keys):
                doc = json.loads(original)
                obj = doc
                for key in keys[:-1]:
                    obj = obj[key]
                obj[keys[-1]] = value
                path.write_text(json.dumps(doc), encoding="utf8")
                self.run_tool("build", "--reports", reports, code=1)
                self.assertFalse(self.out.exists())
        path.unlink()
        self.run_tool("build", "--reports", reports, code=1)

    def test_commit_must_cover_exactly_the_public_blobs(self):
        # Temporary Git fixture only. Never configure a remote or write the caller's checkout.
        src = self.temp / "public"
        subprocess.check_output([*PY, "tools/public_source.py", "export", src], cwd=ROOT)
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_ALLOW_PROTOCOL="file",
            GIT_CEILING_DIRECTORIES=str(self.temp),
            GIT_TERMINAL_PROMPT="0",
        )

        def git(*args):
            return (
                subprocess.check_output(
                    ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args],
                    env=env,
                    cwd=src,
                )
                .decode()
                .strip()
            )

        git("init", "--quiet", "--template=", "--initial-branch=main", "--object-format=sha1")
        git("add", "--force", "--", ".")
        git("commit", "--quiet", "-m", "Synthetic public tree")
        args = ("--reports", self.evidence(), "--commit")
        head = git("rev-parse", "HEAD")
        self.run_tool("build", *args, head, root=src, env=env)
        self.assertEqual(json.loads((self.out / MANIFEST).read_bytes())["commit"], head)
        self.run_tool("verify", *args, head, root=src, env=env)
        (src / "unexpected").write_bytes(b"fixture")
        git("add", "unexpected")
        git("commit", "--quiet", "-m", "Synthetic extra path")
        self.run_tool("verify", *args, head, root=src, env=env, code=1)
        other = self.temp / "other"
        self.run_tool("build", *args, git("rev-parse", "HEAD"), root=src, env=env, output=other, code=1)
        self.assertFalse(other.exists())

    def test_no_unverified_commit(self):
        self.run_tool("build", "--reports", self.evidence(), "--commit", "1" * 40, code=1)
        self.assertFalse(self.out.exists())

    def test_docs_describe_the_offline_windows_kit_and_separate_gates(self):
        text = (ROOT / "docs/release.md").read_text(encoding="utf8")
        for keyword in (
            PORTABLE + ".zip",
            MANIFEST,
            SUMMARY,
            "tools/release_assets.py",
            "--source-sha256",
            "gh release verify-asset",
            "online-rollback",
            "--reports",
        ):
            self.assertIn(keyword, text)
        self.assertIn("tools/test_release_assets.py", (ROOT / ".github/workflows/ci.yml").read_text("utf8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
