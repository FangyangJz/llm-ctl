"""Opt-in admission and idle shutdown for the single-process Web console."""
import asyncio
import hashlib
import json
import time
from collections import deque

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field


class Rule(BaseModel):
    enabled: bool = False
    minutes: int = Field(default=0, ge=0, le=1440)
    pressure: bool = False
    check: bool = False
    reserve: float = Field(default=2, ge=0, le=1024)
    timeout: int = Field(default=300, ge=10, le=3600)


def identity(s):
    return hashlib.sha256(json.dumps(s, sort_keys=True).encode()).hexdigest()


def gpu(s):
    return int(s.get("gpus") or "0")


class Scheduler:
    def __init__(self, root, read, write, run, action, gpu_info, lock):
        self.file = root / "scheduler.json"
        self.read, self.write, self.run = read, write, run
        self.action, self.gpu_info, self.lock = action, gpu_info, lock
        self.rules = json.loads(self.file.read_text()) if self.file.exists() else {}
        self.owned, self.last, self.busy = {}, {}, {}
        self.events = deque(maxlen=40)
        self.gate = asyncio.Lock()

    def log(self, sid, text):
        self.events.appendleft(dict(time=time.time(), sid=sid, text=text))

    def rule(self, s):
        saved = self.rules.get(s["id"], {})
        if saved.get("identity") == identity(s):
            return Rule(**saved)
        return Rule()

    def configure(self, sid: str, rule: Rule):
        with self.lock:
            s = next((s for s in self.read()["services"] if s["id"] == sid), None)
            if not s or s["kind"] == "gateway":
                raise HTTPException(404, "模型服务不存在")
            if rule.enabled and (rule.check or rule.pressure):
                try:
                    if gpu(s) < 0 or not 0 < float(s["mem_fraction"]) <= 1:
                        raise ValueError
                except (KeyError, TypeError, ValueError):
                    raise HTTPException(400, "显存调度需要单个 GPU 编号和有效显存比例")
            if rule.enabled and not s.get("model_path"):
                raise HTTPException(400, "请先配置模型路径")
            rules = {**self.rules, sid: dict(**rule.model_dump(), identity=identity(s))}
            self.write(self.file, json.dumps(rules))
            self.rules = rules
            if not rule.enabled:
                self.owned.pop(sid, None)
            self.log(sid, "已更新策略" if rule.enabled else "已关闭自动管理")

    def snapshot(self):
        policies = {}
        for s in self.read()["services"]:
            if s["kind"] == "gateway":
                continue
            sid = s["id"]
            rule = self.rule(s)
            policies[sid] = dict(rule=rule.model_dump(), owned=sid in self.owned and rule.enabled,
                                 active=self.busy.get(sid, 0), idle=int(self.idle(sid)))
        return dict(policies=policies, events=list(self.events))

    def router(self):
        routes = APIRouter()
        routes.get("/api/scheduler")(self.snapshot)
        routes.post("/api/scheduler/{sid}")(self.configure)
        return routes

    def idle(self, sid):
        return 0 if self.busy.get(sid) or sid not in self.last else time.monotonic() - self.last[sid]

    def release(self, sid):
        if sid:
            self.busy[sid] -= 1
            self.last[sid] = time.monotonic()

    async def acquire(self, service, model):
        services = self.read()["services"]
        direct = [s for s in services if s["id"] == service and s["kind"] != "gateway"]
        targets = direct or [s for s in services if s.get("served_model_name") == model]
        if len(targets) != 1:
            return None
        s = targets[0]
        sid = s["id"]
        self.busy[sid] = self.busy.get(sid, 0) + 1
        try:
            if not self.rule(s).enabled:
                return sid
            async with self.gate:
                if not await self.ready(s):
                    await self.load(s)
            return sid
        except BaseException as exc:
            self.release(sid)
            self.log(sid, str(getattr(exc, "detail", "加载中断"))[:200])
            raise

    async def ready(self, s):
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=2) as client:
                res = await client.get(f"http://127.0.0.1:{s['port']}/v1/models")
                return res.is_success and any(m["id"] == s["served_model_name"] for m in res.json()["data"])
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return False

    def inspect(self, s):
        names = self.run("ps", "-a", "--format", "{{.Names}}").splitlines()
        if s["container"] not in names:
            return None
        info = self.run("inspect", "--format", "{{.Id}} {{.State.StartedAt}} {{.State.Running}}",
                        s["container"]).strip().split()
        if len(info) != 3:
            raise HTTPException(503, "无法确认容器身份")
        return tuple(info)

    def current(self, s):
        return s in self.read()["services"] and self.rule(s).enabled

    def start(self, s):
        with self.lock:
            if not self.current(s):
                raise HTTPException(409, "配置已变更，请重试")
            before = self.inspect(s)
            if before and before[-1] == "true":
                return
            self.action(s["id"], "start")
            after = self.inspect(s)
            if after and after[-1] == "true":
                self.owned[s["id"]] = (identity(s), after)
                self.log(s["id"], "已按需启动，等待模型就绪")

    def stop(self, s, reason):
        with self.lock:
            sid = s["id"]
            owner = self.owned.get(sid)
            if not owner or self.busy.get(sid) or not self.current(s):
                return False
            rule = self.rule(s)
            if reason == "空闲" and (not rule.minutes or self.idle(sid) < rule.minutes * 60):
                return False
            if reason == "显存不足" and (not rule.pressure or self.idle(sid) < 30):
                return False
            if owner != (identity(s), self.inspect(s)):
                self.owned.pop(sid, None)
                self.log(sid, "容器已变化，取消自动卸载")
                return False
            self.run("stop", owner[1][0])
            self.owned.pop(sid, None)
            self.log(sid, reason + "，已停止容器")
            return True

    def room(self, s, rule):
        for index, _, used, total, _ in self.gpu_info():
            if index == gpu(s):
                need = total * float(s["mem_fraction"]) + rule.reserve * 1024
                if need > total:
                    raise HTTPException(409, "目标显存与预留之和超过单卡容量")
                return (total - used - need) / 1024
        raise HTTPException(503, "无法读取目标 GPU，未执行自动启停")

    async def load(self, s):
        rule = self.rule(s)
        before = await asyncio.to_thread(self.inspect, s)
        if not before or before[-1] != "true":
            if rule.check:
                free = await asyncio.to_thread(self.room, s, rule)
                candidates = sorted(self.read()["services"], key=lambda x: self.last.get(x["id"], 0))
                for other in candidates:
                    if free >= 0:
                        break
                    if (other["id"] in self.owned and self.rule(other).pressure
                            and gpu(other) == gpu(s) and await asyncio.to_thread(self.stop, other, "显存不足")):
                        await asyncio.sleep(1)
                        free = await asyncio.to_thread(self.room, s, rule)
                if free < 0:
                    raise HTTPException(409, f"可用显存仍差 {-free:.2f} GiB，未启动模型")
            await asyncio.to_thread(self.start, s)
        deadline = time.monotonic() + rule.timeout
        while time.monotonic() < deadline:
            if await self.ready(s):
                self.log(s["id"], "模型已就绪")
                return
            if not self.current(s):
                raise HTTPException(409, "策略或配置已变化")
            await asyncio.sleep(2)
        raise HTTPException(504, "模型加载超时，请查看服务日志")

    async def sweep(self):
        while True:
            await asyncio.sleep(15)
            try:
                async with self.gate:
                    for s in self.read()["services"]:
                        if s["id"] in self.owned:
                            await asyncio.to_thread(self.stop, s, "空闲")
            except Exception as exc:
                self.log("scheduler", str(getattr(exc, "detail", exc))[:160])
