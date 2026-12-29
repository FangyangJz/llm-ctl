"""Run with xvfb-run -a python3 -m unittest test_desktop_close."""
import os
import subprocess
import time
import unittest
from unittest.mock import patch

import llm_ctl


@unittest.skipUnless(os.environ.get("DISPLAY"), "需要 X11 或 xvfb-run")
class DesktopCloseTest(unittest.TestCase):
    def test_close_with_log_windows(self):
        processes = []
        spawn = subprocess.Popen

        def fake_logs(*args, **kwargs):
            p = spawn(["sleep", "10"], **kwargs)
            processes.append(p)
            return p

        with patch.object(llm_ctl, "load_config", return_value=llm_ctl.DEFAULT_CONFIG), \
                patch.object(llm_ctl.App, "_check_docker_perm"), \
                patch.object(llm_ctl.App, "_poll_worker"), \
                patch.object(llm_ctl.subprocess, "Popen", side_effect=fake_logs):
            app = llm_ctl.App()
            try:
                for svc in llm_ctl.DEFAULT_CONFIG["services"][:2]:
                    app.open_logs(svc)
                deadline = time.monotonic() + 2
                while len(processes) < 2 and time.monotonic() < deadline:
                    app.update()
                    time.sleep(.01)
                self.assertEqual(len(processes), 2)
                app.tk.call(app.protocol("WM_DELETE_WINDOW"))
                app._on_close()
                self.assertFalse(app._log_windows)
                for p in processes:
                    self.assertIsNotNone(p.wait(timeout=2))
            finally:
                for p in processes:
                    if p.poll() is None:
                        p.kill()
                        p.wait()
