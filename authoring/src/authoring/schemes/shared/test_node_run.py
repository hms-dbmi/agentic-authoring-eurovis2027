"""python -m unittest discover -s src/authoring/schemes/shared -p 'test_node_run.py'"""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from schemes.shared import node_run

# Like Puppeteer: a detached "browser", killed by its group on SIGTERM, while node keeps running.
PUPPETEER_LIKE = """
const { spawn } = require("child_process");
const fs = require("fs");
const browser = spawn("sleep", ["60"], { detached: true, stdio: "ignore" });
fs.writeFileSync(process.argv[1], String(browser.pid));
process.on("SIGTERM", () => { try { process.kill(-browser.pid, "SIGKILL"); } catch {} });
setInterval(() => {}, 1000);
"""


def alive(pid: int) -> bool:
    # the browser is node's child, not ours; once node is gone init reaps it
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class NodeRunTests(unittest.TestCase):
    def setUp(self):
        self.pid_file = tempfile.mktemp()
        node_run.GRACE = 2

    def browser_pid(self) -> int:
        return int(Path(self.pid_file).read_text())

    def test_timeout_takes_the_detached_browser_down(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            node_run.run_node(["node", "-e", PUPPETEER_LIKE, self.pid_file], timeout=2)
        time.sleep(0.5)
        self.assertFalse(alive(self.browser_pid()), "browser outlived the timeout")

    def test_node_ignoring_sigterm_is_killed_after_grace(self):
        script = "process.on('SIGTERM', () => {}); setInterval(() => {}, 1000);"
        t = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            node_run.run_node(["node", "-e", script], timeout=1)
        self.assertLess(time.monotonic() - t, 1 + node_run.GRACE + 2)

    def test_normal_run_returns_output(self):
        p = node_run.run_node(["node", "-e", "console.log('ok')"], timeout=10)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "ok"))


if __name__ == "__main__":
    unittest.main()
