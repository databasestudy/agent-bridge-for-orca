"""Replay the quick-start pair through simulated Orca without dispatching work."""

import concurrent.futures
import re
import unittest

from fixtures import ROOT, lab


class GuideRouting(unittest.TestCase):
    def test_local_and_full_pair(self):
        for name in ("quickstart.md", "quickstart.en.md"):
            with self.subTest(name=name), lab() as host:
                guide = (ROOT / "docs" / name).read_text("utf8")
                cards = re.findall(r"(?ms)^~~~text\n(【执行边界】.*?)\n~~~$", guide)
                self.assertGreaterEqual(len(cards), 2, "Missing concurrent example pair")
                for index, spec in enumerate(cards[:2]):
                    (host.here / f"派单 {index}.md").write_text(spec, "utf8")
                    host.tasks[index]["spec"] = spec
                host.flush()
                with concurrent.futures.ThreadPoolExecutor(2) as pool:
                    list(pool.map(host.hook, (0, 1)))
                    results = list(pool.map(host.decide, (1, 0)))
                self.assertEqual([r[0] for r in results], ["full", "local"], host.stats())
                self.assertEqual(host.calls("version"), 1)
