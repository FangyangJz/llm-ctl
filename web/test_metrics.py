import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from web.metrics import Monitor, engine_counts


class TestRelay(unittest.IsolatedAsyncioTestCase):
    def test_counters(self):
        self.assertEqual(engine_counts("""
sglang:num_requests_total{model="a"} 2
sglang:prompt_tokens_total 3.0
sglang:generation_tokens_total{model="a"} 4e1
sglang:generation_tokens_total{model="b"} 5
"""), dict(count=2, prompt=3, output=45))
        self.assertEqual(engine_counts('vllm:request_success_total{reason="stop"} 3'), {"count": 3})

    async def test_streams(self):
        for route in ("chat/completions", "completions", "responses"):
            calls = []
            def handler(req):
                calls.append(json.loads(req.content))
                if route == "responses":
                    return httpx.Response(200, text='data: {"type":"response.completed","response":{"usage":{"input_tokens":2,"output_tokens":3}}}\n\n')
                if route == "completions" and len(calls) == 1:
                    return httpx.Response(422, text="unsupported stream_options")
                return httpx.Response(200, text='data: {"usage":{"prompt_tokens":2,"completion_tokens":3}}\n\ndata: [DONE]\n\n')

            client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            with tempfile.TemporaryDirectory() as d, patch("web.metrics.httpx.AsyncClient", return_value=client) as factory:
                monitor = Monitor(Path(d))
                res = await monitor.relay("http://localhost/v1/" + route, {"stream": True}, "gw")
                factory.assert_called_once_with(trust_env=False, timeout=300)
                body = "".join([s async for s in res.body_iterator])
                report = monitor.report()
                self.assertEqual((report["count"], report["ok"], report["prompt"], report["output"]), (1, 1, 2, 3))
                if route == "responses":
                    self.assertNotIn("stream_options", calls[0])
                    self.assertNotIn("[DONE]", body)
                else:
                    self.assertTrue(calls[0]["stream_options"]["include_usage"])
                if route == "completions":
                    self.assertNotIn("stream_options", calls[1])
