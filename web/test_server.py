"""Run from repository root after building the UI."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import llm_ctl

tmp = tempfile.TemporaryDirectory()
base = Path(tmp.name)
old = base / "desktop.json"
old.write_text(json.dumps(llm_ctl.DEFAULT_CONFIG))
with patch.dict(os.environ, LLM_WEB_HOME=str(base / "web"), LLM_MODEL_DIR=str(base / "models")), patch.object(llm_ctl, "CONFIG_PATH", str(old)):
    from web import server

client = TestClient(server.app, base_url="http://localhost", headers={"X-Ctl": "1"})


class TestConsole(unittest.TestCase):
    def setUp(self):
        self.before = server.config.read_bytes()
        self.addCleanup(server.config.write_bytes, self.before)

    def test_guard(self):
        self.assertEqual(client.get("/api/chats", headers={"Origin": "https://example.org"}).status_code, 403)
        self.assertEqual(client.get("/api/chats", headers={"X-Ctl": ""}).status_code, 403)

    def test_actions(self):
        with patch.object(server.docker, "run", return_value=(0, "sglang-qwen4\n", "")) as mock:
            for action in ("start", "restart", "stop"):
                server.action("qwen4", action)
                mock.assert_called_with([action, "sglang-qwen4"])
            server.action("qwen4", "rebuild")
            self.assertEqual(mock.call_args_list[-2].args[0], ["rm", "-f", "sglang-qwen4"])
            self.assertEqual(mock.call_args.args[0][0], "run")
            server.action("gateway", "yaml")
            self.assertIn("qwen4", server.yaml_path.read_text())
            self.assertIn("  request_timeout: 300", server.yaml_path.read_text())
            self.assertIn("  timeout: 300\n  stream_timeout: 300", server.yaml_path.read_text())
            self.assertIn(str(base / "web"), server.action("gateway", "command"))

    def test_isolation(self):
        svc = server.read()["services"][0]
        svc["name"] = "edited"
        client.post("/api/service", json={"service": svc, "original": svc["id"]}).raise_for_status()
        self.assertEqual(server.read()["services"][0]["name"], "edited")
        self.assertEqual(json.loads(old.read_text()), llm_ctl.DEFAULT_CONFIG)
        self.assertTrue(client.post("/api/plan", json=dict(gpu="pro6000", head=8,
                        concs={"qwen4": 8}, protect=[], apply=True)).json()["feasible"])
        self.assertEqual(json.loads(old.read_text()), llm_ctl.DEFAULT_CONFIG)

    def test_status(self):
        rows = [(0, "GPU", 200, 800, 25)]
        with patch.object(server.legacy, "gpu_info", return_value=rows), patch.object(
                server, "run", return_value="sglang-qwen4\trunning"), patch.object(server.legacy, "port_open", return_value=True):
            data = client.get("/api/status").json()
            self.assertEqual(data["gpu"][0][-1], 25)
            self.assertEqual(data["services"][0]["state"], "running")

    def test_chat_history(self):
        chat = {"id": "1", "messages": [{"role": "user", "content": "hello"}]}
        client.post("/api/chats", json=chat).raise_for_status()
        self.assertEqual(client.get("/api/chats").json(), [chat])
        client.post("/api/chats", json={"id": "1", "delete": True}).raise_for_status()
        self.assertEqual(client.get("/api/chats").json(), [])


class TestMetrics(unittest.TestCase):
    def test_usage_and_latency(self):
        from web.metrics import Meter
        m = Meter("Web", "engine", "tiny")
        with patch("web.metrics.time.monotonic", side_effect=[m.start+t for t in (.1, .3, .8, 1.2)]):
            m.observe({"choices": [{"delta": {"role": "assistant", "content": ""}}]})
            self.assertIsNone(m.data["ttft"])
            m.observe({"choices": [{"delta": {"reasoning_content": "thinking"}}]})
            m.observe({"choices": [{"delta": {"content": "answer"}}]})
            self.assertIsNone(m.data["rate"])
            m.observe({"usage": {"prompt_tokens": 8, "completion_tokens": 11}})
        self.assertAlmostEqual(m.data["ttft"], .3)
        self.assertAlmostEqual(m.data["rate"], 20)
        self.assertEqual(m.data["prompt"], 8)
        self.assertNotIn("thinking", json.dumps(m.data))

    def test_aggregates(self):
        from web.metrics import Meter, Monitor
        with tempfile.TemporaryDirectory() as d:
            monitor = Monitor(Path(d))
            for status in ("ok", "error", "cancelled"):
                m = Meter("API", "gateway", "tiny")
                m.data.update(ttft=.2 if status == "ok" else 4, rate=5 if status == "ok" else 99)
                monitor.finish(m, status)
            data = monitor.report()
            self.assertEqual((data["ok"], data["failed"], data["count"]), (1, 1, 3))
            self.assertEqual((data["p95"], data["rate"]), (.2, 5))
            self.assertEqual(data["comparison"][0]["samples"], 1)
            self.assertFalse(monitor.report(model="other")["count"])

    def test_balanced(self):
        cfg = server.read()
        cfg["services"][1].update(id="cascade3", kind="vllm")
        with patch.object(server, "read", return_value=cfg):
            args = dict(gpu="pro6000", head=8, concs={"qwen4": 8, "cascade3": 8}, protect=[], balanced=True)
            plan = server.plan(args)
            self.assertTrue(plan["feasible"])
            self.assertEqual(plan["rows"][0]["ctx"], plan["rows"][1]["ctx"])
            self.assertLessEqual(plan["used_gib"], plan["avail_gib"])
            self.assertFalse(server.plan(dict(args, gpu="5060ti"))["feasible"])
