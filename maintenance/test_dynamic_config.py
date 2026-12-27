"""Only synthetic TOML and in-memory inventory snapshots."""

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dynamic_config as dc

HEADER = b"[mcp_servers.node_repl.env]\n"
KEY = b"SKY_CUA_NATIVE_PIPE_DIRECTORY"
PREFIX = rb"\\.\pipe\codex-computer-use-"
FIRST = b"11111111-bbbb-4ccc-8ddd-000000000001"
SECOND = b"22222222-aaaa-4000-b000-cccccccccccc"
FIELD = KEY + b" = '" + PREFIX + FIRST + b"'\n"
RAW = b'approval_policy = "on-request"\n' + HEADER + FIELD + b'EXTRA = "unchanged"\n'


class PipeRotation(unittest.TestCase):
    def test_new_id_only_is_ignored(self):
        for newline in (b"\n", b"\r\n"):
            before = RAW.replace(b"\n", newline)
            after = before.replace(FIRST, SECOND)
            with self.subTest(newline=newline):
                self.assertEqual(dc.normalize(before), dc.normalize(after))
                self.assertEqual(dc.normalize(dc.normalize(before)), dc.normalize(before))
                self.assertIn(KEY + b" = '" + PREFIX, dc.normalize(before))
                self.assertEqual(dc.normalize(HEADER + FIELD.rstrip()), dc.normalize(HEADER + FIELD).rstrip())

    def test_other_bytes_are_still_protected(self):
        for altered in (
            RAW.replace(FIELD, b""),
            RAW.replace(b"on-request", b"never"),
            RAW.replace(b"unchanged", b"changed"),
            RAW.replace(b"\n", b"\r\n"),
            RAW + b"# comment\n",
            RAW + b'OTHER = "' + FIRST + b'"\n',
            RAW + b"EXTRA_PERMISSION = true\n",
        ):
            with self.subTest(altered=altered):
                self.assertNotEqual(dc.normalize(RAW), dc.normalize(altered.replace(FIRST, SECOND)))
        self.assertIn(FIRST, dc.normalize(RAW + b'OTHER = "' + FIRST + b'"\n'))

    def test_unreviewed_addresses_and_lookalikes_remain_exact(self):
        for wrong in (
            FIRST.upper(),
            FIRST.replace(b"4ccc", b"7ccc"),
            FIRST.replace(b"8ddd", b"0ddd"),
            FIRST[:-1],
            b"../" + FIRST,
            FIRST + b"/suffix",
            FIRST + b"\\child",
            b"__DYNAMIC__",
            b"",
        ):
            with self.subTest(wrong=wrong):
                raw = RAW.replace(FIRST, wrong)
                self.assertEqual(dc.normalize(raw), raw)
                self.assertNotEqual(dc.normalize(RAW), raw)
        for prefix in (b"", rb"\\other\pipe\codex-computer-use-", rb"\\.\pipe\other-"):
            raw = RAW.replace(PREFIX, prefix)
            self.assertEqual(dc.normalize(raw), raw)

    def test_decoys_invalid_config_or_ambiguous_key_fall_back_to_exact_bytes(self):
        escaped = b'"\\u0053KY_CUA_NATIVE_PIPE_DIRECTORY"'
        for raw in (
            FIELD,
            RAW.replace(HEADER, b"[mcp_servers.other.env]\n"),
            RAW.replace(HEADER, b"[[mcp_servers.node_repl.env]]\n"),
            RAW.replace(KEY, b"OTHER_" + KEY),
            RAW.replace(KEY, b"# " + KEY),
            RAW + FIELD,
            RAW + FIELD.replace(KEY, KEY.lower()),
            RAW + b"[other]\n" + FIELD,
            RAW + b"[other]\n" + escaped + b" = 'extra'\n",
            RAW + b"[[other]]\n" + escaped + b" = 'extra'\n",
            RAW + b"\xff",
            RAW + b"[malformed",
            b'note = """\n' + HEADER + FIELD.replace(b"\\", b"\\\\") + b'"""\n',
            HEADER + b'note = """\n' + FIELD + b'"""\n',
            HEADER + FIELD.replace(KEY, escaped) + b"note = '''\n" + FIELD + b"'''\n",
        ):
            with self.subTest(raw=raw):
                self.assertEqual(dc.normalize(raw), raw)

    def test_comparison_view_leaves_backup_and_other_files_exact(self):
        data = {"files": {dc.CONFIG: RAW, "other.toml": RAW}, "dirs": [], "ui": {"mode": "local"}}
        original = copy.deepcopy(data)
        result = dc.snapshot(data)
        self.assertEqual(data, original)
        self.assertEqual(result["files"][dc.CONFIG], dc.normalize(RAW))
        self.assertEqual(result["files"]["other.toml"], RAW)
        self.assertEqual(set(result), set(original))
        result["files"]["other.toml"] = b"changed"
        self.assertEqual(data, original)
        self.assertNotEqual(dc.snapshot(data), dc.snapshot(dict(data, files={"other.toml": RAW})))


if __name__ == "__main__":
    unittest.main()
