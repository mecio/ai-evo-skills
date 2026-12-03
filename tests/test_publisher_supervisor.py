from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from ai_evo_skills.publisher_supervisor import PublisherLifecycle


class PublisherLifecycleTests(unittest.TestCase):
    def test_detached_start_status_stop_and_restart(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "integrations" / "connectors" / "discord").mkdir(parents=True)
            worker = root / "worker.py"
            worker.write_text(
                "import signal, time\n"
                "from pathlib import Path\n"
                "from ai_evo_skills.publisher_supervisor import PublisherLifecycle\n"
                "signal.signal(signal.SIGTERM, lambda *_: exit(0))\n"
                "with PublisherLifecycle(Path.cwd()).running():\n"
                "    while True: time.sleep(0.1)\n",
                encoding="utf-8",
            )
            lifecycle = PublisherLifecycle(root)
            self.assertEqual("stopped", lifecycle.status()["status"])
            try:
                first = lifecycle.start((sys.executable, str(worker)), root)
                self.assertEqual("running", first["status"])
                self.assertEqual(first["pid"], lifecycle.status()["pid"])
                self.assertEqual("stopped", lifecycle.stop()["status"])
                second = lifecycle.start((sys.executable, str(worker)), root)
                self.assertEqual("running", second["status"])
                self.assertNotEqual(first["pid"], second["pid"])
            finally:
                lifecycle.stop()
            self.assertEqual("stopped", lifecycle.status()["status"])


if __name__ == "__main__":
    unittest.main()
