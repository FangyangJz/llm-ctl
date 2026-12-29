"""Request measurements for the local chat relay. No prompts or answers are logged."""
import asyncio
from collections import deque
import re
import json
import math
import logging
import sqlite3
import time
from contextlib import closing

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
import anyio


def engine_counts(text):
    names = {"sglang:num_requests_total": "count", "vllm:request_success_total": "count"}
    for engine in ("sglang", "vllm"):
        names[f"{engine}:prompt_tokens_total"] = "prompt"
        names[f"{engine}:generation_tokens_total"] = "output"
    names.update({
        "sglang:num_running_reqs": "running", "sglang:num_queue_reqs": "waiting",
        "sglang:token_usage": "kv", "sglang:gen_throughput": "throughput",
        "sglang:num_used_tokens": "used", "sglang:max_total_num_tokens": "capacity",
        "vllm:num_requests_running": "running", "vllm:num_requests_waiting": "waiting",
        "vllm:kv_cache_usage_perc": "kv", "vllm:gpu_cache_usage_perc": "kv",
    })
    totals = {}
    for line in text.splitlines():
        name = re.split(r"[{\s]", line, maxsplit=1)[0]
        if name not in names:
            continue
        sample = line.rsplit("}", 1)[-1] if "{" in line else line[len(name):]
        try:
            value = float(sample.split()[0])
            if not math.isfinite(value) or value < 0:
                continue
        except (ValueError, IndexError, OverflowError):
            continue
        key = names[name]
        if key == "kv":
            totals[key] = max(totals.get(key, 0), value)
        else:
            totals[key] = totals.get(key, 0) + (value if key == "throughput" else int(value))
    return totals


async def engine_stats(client, svc):
    row = dict(service=svc["id"], model=svc.get("served_model_name"), kind=svc["kind"])
    try:
        res = await client.get(f"http://127.0.0.1:{svc['port']}/metrics")
        if res.status_code == 404 and svc["kind"] == "sglang":
            return dict(row, message="需重建容器启用指标")
        res.raise_for_status()
        counts = engine_counts(res.text)
        return {**row, **counts, "sampled": time.time()} if counts else dict(row, message="暂无计数")
    except httpx.HTTPError:
        return dict(row, message="离线或指标不可用")


class LoadHistory:
    """One hour of engine gauges, shared by all local dashboards."""

    def __init__(self):
        self.series = {}
        self.latest = None

    def record(self, rows, cards=()):
        gpu = {str(index): util for index, _, _, _, util in cards if 0 <= util <= 100}
        live = {}
        for row in rows:
            key = (row["service"], row["model"])
            points = live[key] = self.series.get(key, deque(maxlen=1441))
            now = row.get("sampled", time.time())
            while points and points[0][0] < now - 3600:
                points.popleft()
            if "sampled" not in row:
                continue
            speed = row.get("throughput")
            if row.get("running") == 0:
                speed = 0
            elif speed is None and points and row.get("output") is not None:
                previous = points[-1]
                dt = now - previous[0]
                if 0 < dt < 8 and previous[6] is not None and row["output"] >= previous[6]:
                    speed = (row["output"] - previous[6]) / dt
            points.append((now, row.get("running"), row.get("waiting"), row.get("kv"),
                           speed, gpu, row.get("output")))
        self.series = live
        self.latest = rows

    def snapshot(self, model):
        return [dict(row, trend=[p[:6] for p in self.series[row["service"], row["model"]]])
                for row in self.latest if not model or row["model"] == model]

    async def collect(self, read, gpu_info):
        async with httpx.AsyncClient(trust_env=False, timeout=1) as client:
            while True:
                start = time.monotonic()
                try:
                    engines = [s for s in read()["services"] if s["kind"] in ("sglang", "vllm")]
                    # Poll the host once alongside all engines, independent of open tabs.
                    cards, *rows = await asyncio.gather(
                        asyncio.to_thread(gpu_info), *(engine_stats(client, s) for s in engines))
                    self.record(rows, cards)
                except Exception:
                    self.latest = None
                    logging.exception("Engine sampling failed")
                await asyncio.sleep(max(.1, 2.5 - (time.monotonic() - start)))


class Meter:
    def __init__(self, source, service, model):
        self.start = time.monotonic()
        self.first = self.last = self.initial_count = None
        self.data = dict(source=source, service=service, model=model, started=time.time(),
                         prompt=None, output=None, ttft=None, rate=None, seconds=0, state="active")

    def observe(self, packet):
        now = time.monotonic()
        usage = packet.get("usage") or (packet.get("response") or {}).get("usage") or {}
        if "input_tokens" in usage:
            usage = dict(prompt_tokens=usage["input_tokens"], completion_tokens=usage.get("output_tokens"))
        for name, key in [("prompt", "prompt_tokens"), ("output", "completion_tokens")]:
            if isinstance(usage.get(key), int):
                self.data[name] = usage[key]
        choices = packet.get("choices") or []
        delta = choices[0].get("delta") or {} if choices else {}
        event = packet.get("type")
        if (event == "response.output_text.delta" or (choices and choices[0].get("text"))
                or any(delta.get(k) for k in ("content", "reasoning_content", "reasoning", "tool_calls"))):
            if self.first is None:
                self.first = now
                self.initial_count = self.data["output"] or 1
                self.data["ttft"] = now - self.start
            self.last = now
        if self.first is not None and self.last > self.first and self.data["output"]:
            count = self.data["output"] - self.initial_count
            if count > 0:
                self.data["rate"] = count / (self.last - self.first)
        self.data["seconds"] = now - self.start
        return event in ("response.completed", "response.failed", "response.incomplete") or bool(choices and choices[0].get("finish_reason"))


class Monitor:
    def __init__(self, root, manager=None):
        self.manager = manager
        self.db = root / "requests.sqlite"
        self.active = set()
        self.load = LoadHistory()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS requests(started REAL, body TEXT)")
            db.execute("CREATE INDEX IF NOT EXISTS by_time ON requests(started)")

    def finish(self, meter, state):
        self.active.discard(meter)
        if self.manager:
            self.manager.release(getattr(meter, "lease", None))
        meter.data.update(state=state, seconds=time.monotonic() - meter.start)
        try:
            self._persist(meter)
        except sqlite3.Error:
            logging.exception("无法保存请求指标")

    def _persist(self, meter):
        with closing(sqlite3.connect(self.db, timeout=0.1)) as db, db:
            db.execute("INSERT INTO requests VALUES (?,?)",
                       (meter.data["started"], json.dumps(meter.data)))
            db.execute("DELETE FROM requests WHERE started < ?", (time.time() - 30 * 86400,))

    @staticmethod
    def summarize(rows):
        ok = [r for r in rows if r["state"] == "ok"]
        times = sorted(r["ttft"] for r in ok if r["ttft"] is not None)
        rates = [r["rate"] for r in ok if r["rate"] is not None]
        return dict(count=len(rows), ok=len(ok), samples=len(rates),
                    p95=times[math.ceil(len(times)*.95)-1] if times else None,
                    rate=sum(rates)/len(rates) if rates else None)

    def report(self, hours: int = 24, model: str = ""):
        if hours not in (1, 24, 168, 720):
            raise HTTPException(400, "无效时间范围")
        with closing(sqlite3.connect(self.db)) as db:
            rows = [json.loads(r[0]) for r in db.execute(
                "SELECT body FROM requests WHERE started>=? ORDER BY started DESC",
                (time.time() - hours * 3600,))]
        models = sorted({r["model"] for r in rows})
        if model:
            rows = [r for r in rows if r["model"] == model]
        groups = {}
        for row in rows:
            groups.setdefault((row["model"], row["service"]), []).append(row)
        comparison = [dict(model=name, service=service, **self.summarize(items))
                      for (name, service), items in groups.items()]
        return dict(rows=rows[:100], models=models, comparison=comparison,
                    failed=sum(r["state"] == "error" for r in rows),
                    prompt=sum(r["prompt"] or 0 for r in rows),
                    output=sum(r["output"] or 0 for r in rows),
                    inputs=sum(r["prompt"] is not None for r in rows),
                    outputs=sum(r["output"] is not None for r in rows),
                    measured=sum(r["output"] is not None or r["prompt"] is not None for r in rows),
                    **self.summarize(rows))

    async def relay(self, endpoint, payload, service, web=False, headers=None):
        meter = Meter("Web" if web else "API", service, str(payload.get("model", ""))[:200])
        self.active.add(meter)
        client = httpx.AsyncClient(trust_env=False, timeout=300)
        streaming = payload.get("stream", False)
        responses = endpoint.endswith("/responses")
        original = payload.get("stream_options")
        auto = streaming and not responses and (original is None or isinstance(original, dict))
        if auto:
            options = {"include_usage": True, **(original or {})}
            if web:
                options["continuous_usage_stats"] = True
            payload = dict(payload, stream_options=options)

        async def send():
            req = client.build_request("POST", endpoint, json=payload, headers=headers)
            return await client.send(req, stream=True)

        try:
            if self.manager:
                meter.lease = await self.manager.acquire(service, payload.get("model"))
            res = await send()
            while auto and res.status_code in (400, 422):
                detail = (await res.aread()).decode(errors="replace")
                if not any(key in detail for key in ("stream_options", "continuous_usage_stats", "include_usage")):
                    break
                if web and "continuous_usage_stats" in options:
                    options.pop("continuous_usage_stats")
                elif options != original:
                    if original is None:
                        payload.pop("stream_options")
                    else:
                        payload["stream_options"] = original
                    auto = False
                else:
                    break
                res = await send()
            if res.is_error or not streaming:
                body = await res.aread()
                if not res.is_error:
                    meter.observe(json.loads(body))
                self.finish(meter, "error" if res.is_error else "ok")
                await client.aclose()
                return Response(body, status_code=res.status_code,
                                media_type=res.headers.get("content-type", "application/json"))
        except BaseException as exc:
            self.finish(meter, "cancelled" if isinstance(exc, anyio.get_cancelled_exc_class()) else "error")
            with anyio.CancelScope(shield=True):
                await client.aclose()
            if isinstance(exc, (httpx.HTTPError, ValueError)):
                return JSONResponse({"error": {"message": str(exc) or "连接失败"}}, 502)
            raise

        async def stream():
            state = "cancelled"
            finished = failed = False
            last_update = 0
            try:
                async for line in res.aiter_lines():
                    if not line.startswith("data:"):
                        if not web:
                            yield line + "\n"
                        continue
                    raw = line[5:].strip()
                    if raw == "[DONE]":
                        finished = True
                        break
                    packet = json.loads(raw)
                    failed |= bool(packet.get("error")) or packet.get("type") in ("response.failed", "error")
                    finished |= meter.observe(packet)
                    if web and time.monotonic() - last_update >= .2:
                        packet["ctl"] = meter.data
                        last_update = time.monotonic()
                        yield "data: " + json.dumps(packet) + "\n\n"
                    else:
                        yield line + ("\n\n" if web else "\n")
                state = "ok" if finished and not failed else "error"
                if not finished:
                    yield 'data: {"error":"上游流提前结束"}\n\n'
            except (httpx.HTTPError, ValueError, AttributeError, TypeError):
                state = "error"
                yield 'data: {"error":"上游流读取失败"}\n\n'
            finally:
                self.finish(meter, state)
                with anyio.CancelScope(shield=True):
                    await res.aclose()
                    await client.aclose()
            if web:
                yield "data: " + json.dumps({"ctl": meter.data}) + "\n\n"
            if not responses:
                yield "data: [DONE]\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream")

    def router(self, read):
        routes = APIRouter()

        def gateway(request):
            for svc in read()["services"]:
                if svc["kind"] == "gateway":
                    if request.scope["server"][1] == svc["port"]:
                        raise HTTPException(409, "网关端口与控制台冲突")
                    return svc["id"], f"http://127.0.0.1:{svc['port']}/v1/"
            raise HTTPException(503, "未配置网关")

        def auth(request):
            token = request.headers.get("authorization")
            return {"Authorization": token} if token else {}

        @routes.get("/api/performance")
        async def performance(hours: int = 24, model: str = ""):
            report = await anyio.to_thread.run_sync(self.report, hours, model)
            report["active"] = [dict(m.data, seconds=time.monotonic()-m.start)
                                for m in self.active if not model or m.data["model"] == model]
            report["engines"] = await live(model)
            return report

        @routes.get("/api/live")
        async def live(model: str = ""):
            if self.load.latest is not None:
                return self.load.snapshot(model)
            engines = [s for s in read()["services"] if s["kind"] in ("sglang", "vllm")
                       and (not model or s.get("served_model_name") == model)]
            async with httpx.AsyncClient(trust_env=False, timeout=1) as client:
                return await asyncio.gather(*(engine_stats(client, s) for s in engines))


        @routes.get("/v1/models")
        async def models(request: Request):
            async with httpx.AsyncClient(trust_env=False) as client:
                try:
                    res = await client.get(gateway(request)[1]+"models", headers=auth(request))
                except httpx.HTTPError as exc:
                    raise HTTPException(502, "网关不可用") from exc
                return Response(res.content, res.status_code, media_type="application/json")

        @routes.post("/v1/responses")
        @routes.post("/v1/embeddings")
        @routes.post("/v1/completions")
        @routes.post("/v1/chat/completions")
        async def completions(request: Request, payload: dict):
            sid, base = gateway(request)
            return await self.relay(base + request.url.path.split("/v1/", 1)[1], payload, sid, headers=auth(request))

        return routes
