"""Run the inspection helpers' fixtures without a server, browser or network."""

import shutil
import subprocess
import unittest
from pathlib import Path

NODE = shutil.which("node")
ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(NODE, "Node.js is optional outside the browser CI job")
class PilotInspectionTests(unittest.TestCase):
    def test_offline_inspection_fixtures(self):
        result = subprocess.run(  # noqa: S603
            [NODE, "--test", str(ROOT / "scripts/pilot_inspection.test.mjs")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
