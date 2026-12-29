import asyncio
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock

from fastapi import HTTPException
from web.scheduler import Rule, Scheduler


class TestScheduler(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.services = [dict(id=k, kind="sglang", container=k, served_model_name=k,
                              model_path=k, gpus="0", mem_fraction="0.6") for k in ("a", "b")]
        self.running = {}
        self.calls = []
        self.gpu = Mock(return_value=[(0, "GPU", 0, 10000, 0)])
        self.s = Scheduler(Path(self.tmp.name), lambda: {"services": self.services},
                           lambda p, data: p.write_text(data), self.run_docker, self.start,
                           self.gpu, threading.RLock())
        self.s.ready = AsyncMock(side_effect=lambda s: s["id"] in self.running)

    def run_docker(self, *args):
        if args[0] == "ps":
            return "\n".join(self.running)
        if args[0] == "inspect":
            return self.running[args[-1]]
        self.calls.append(args)
        self.running.pop(args[-1])

    def start(self, sid, action):
        self.calls.append((action, sid))
        self.running[sid] = f"{sid} now true"

    async def test_disabled(self):
        sid = await self.s.acquire("a", "a")
        self.s.release(sid)
        self.assertFalse(self.calls)
        self.assertFalse(self.s.ready.called)

    async def test_concurrent_and_idle(self):
        self.s.configure("a", Rule(enabled=True, minutes=1))
        leases = await asyncio.gather(self.s.acquire("gateway", "a"), self.s.acquire("a", "a"))
        self.assertEqual(self.calls, [("start", "a")])
        self.s.release(leases[0])
        self.s.last["a"] -= 120
        self.assertFalse(self.s.stop(self.services[0], "空闲"))
        self.s.release(leases[1])
        self.assertFalse(self.s.stop(self.services[0], "空闲"))
        self.s.last["a"] -= 120
        self.assertTrue(self.s.stop(self.services[0], "空闲"))
        self.assertEqual(self.calls[-1], ("stop", "a"))

    async def test_manual_and_restarted(self):
        self.s.configure("a", Rule(enabled=True, minutes=1))
        self.start("a", "manual")
        self.s.release(await self.s.acquire("a", "a"))
        self.s.last["a"] -= 120
        self.assertFalse(self.s.stop(self.services[0], "空闲"))
        self.running.clear()
        self.s.release(await self.s.acquire("a", "a"))
        self.running["a"] = "a later true"
        self.s.last["a"] -= 120
        self.assertFalse(self.s.stop(self.services[0], "空闲"))
        self.assertIn("a", self.running)

    async def test_pressure(self):
        self.s.configure("a", Rule(enabled=True, pressure=True))
        self.s.configure("b", Rule(enabled=True, check=True))
        self.s.release(await self.s.acquire("a", "a"))
        self.s.last["a"] -= 60
        self.gpu.side_effect = [[(0, "GPU", 6000, 10000, 0)], [(0, "GPU", 0, 10000, 0)]]
        self.s.release(await self.s.acquire("b", "b"))
        self.assertEqual(self.calls, [("start", "a"), ("stop", "a"), ("start", "b")])

    async def test_sensor_failure_and_configuration_change(self):
        self.s.configure("a", Rule(enabled=True, check=True))
        self.gpu.return_value = []
        with self.assertRaises(HTTPException):
            await self.s.acquire("a", "a")
        self.assertEqual(self.s.busy["a"], 0)
        self.services[0]["model_path"] = "another"
        self.assertFalse(self.s.rule(self.services[0]).enabled)
        self.assertFalse(self.calls)
