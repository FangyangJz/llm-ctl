import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from web.metrics import Monitor, engine_counts, LoadHistory


class TestRelay(unittest.IsolatedAsyncioTestCase):
    def test_gpu_alignment(self):
        h = LoadHistory()
        cards = [(1, "B", 1, 2, 0), (0, "A", 1, 2, 97)]
        row = dict(service="a", model="m", sampled=1, running=4, waiting=2, kv=.83, throughput=42)
        h.record([row], cards)
        h.record([dict(row, sampled=3.5)], [])
        h.record([dict(row, sampled=6)], cards[::-1])
        points = h.snapshot("m")[0]["trend"]
        self.assertEqual(points[0], (1, 4, 2, .83, 42, {"0": 97, "1": 0}))
        self.assertEqual(points[1][5], {})
        self.assertEqual(points[2][5], points[0][5])

    def test_history_window_and_reset(self):
        history = LoadHistory()
        for t, count in [(1, 10), (3.5, 20), (6, 1), (25, 80)]:
            history.record([dict(service="a", model="m", sampled=t, output=count,
                                 running=2, waiting=0, kv=.45)])
        points = history.snapshot("m")[0]["trend"]
        self.assertEqual([p[4] for p in points], [None, 4, None, None])
        self.assertEqual(history.snapshot("other"), [])
        history.record([dict(service="a", model="m", sampled=3620, running=0)])
        self.assertEqual(len(history.snapshot("m")[0]["trend"]), 2)
        history.record([dict(service="a", model="other", sampled=3622)])
        self.assertEqual(len(history.snapshot("other")[0]["trend"]), 1)
        history.record([dict(service="a", model="other", message="offline")])
        self.assertEqual(history.snapshot("other")[0]["trend"], [])

    def test_live_metrics(self):
        self.assertEqual(engine_counts("""
sglang:num_running_reqs{rank="0"} 14
sglang:num_queue_reqs 0
sglang:token_usage 0.72
sglang:gen_throughput 201.25
sglang:max_total_num_tokens 3180800
sglang:num_used_tokens 2300800
"""), dict(running=14, waiting=0, kv=.72, throughput=201.25,
           capacity=3180800, used=2300800))
        self.assertEqual(engine_counts("""
vllm:kv_cache_usage_perc{engine="0"} 0.65
vllm:kv_cache_usage_perc{engine="1"} 0.91
vllm:num_requests_running 2
vllm:num_requests_waiting 3
vllm:generation_tokens_total NaN
"""), dict(kv=.91, running=2, waiting=3))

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
