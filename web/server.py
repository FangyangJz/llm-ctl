import json
import os
import re
import shlex
import sqlite3
import subprocess
import threading
from pathlib import Path
from contextlib import closing, asynccontextmanager, suppress
import asyncio

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

import llm_ctl as legacy
from web import catalog, metrics, scheduler
import planner

root = Path(os.getenv("LLM_WEB_HOME", Path(legacy.CONFIG_DIR) / "web")).resolve()
root.mkdir(mode=0o700, parents=True, exist_ok=True)
config = root / "config.json"
yaml_path = root / "litellm_config.yaml"
lock = threading.RLock()
docker = legacy.Docker()
builders = dict(sglang=legacy.build_sglang_command, vllm=legacy.build_vllm_command,
                gateway=legacy.build_gateway_command)


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(manager.sweep())
    sampler = asyncio.create_task(monitor.load.collect(read, legacy.gpu_info))
    try:
        yield
    finally:
        sampler.cancel()
        with suppress(asyncio.CancelledError):
            await sampler
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


def write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(data)
    tmp.replace(path)


def save(cfg):
    write(config, json.dumps(cfg, indent=2, ensure_ascii=False))


if not config.exists():
    src = Path(legacy.CONFIG_PATH)
    initial = json.loads(src.read_text()) if src.exists() else json.loads(json.dumps(legacy.DEFAULT_CONFIG))
    for item in initial["services"]:
        if item["kind"] == "gateway":
            old = Path(item.get("config_path", ""))
            if old.is_file() and not yaml_path.exists():
                write(yaml_path, old.read_text())
            item["config_path"] = str(yaml_path)
    save(initial)


def read():
    return json.loads(config.read_text())


@app.middleware("http")
async def guard(request: Request, call_next):
    origin = request.headers.get("origin")
    if (origin and origin != "http://" + request.headers["host"]) or (
        request.url.path.startswith("/api/") and request.headers.get("x-ctl") != "1"
    ):
        return JSONResponse({"detail": "仅允许本机控制台访问"}, 403)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
    response.headers["Cache-Control"] = "no-store"
    return response


def run(*args):
    try:
        code, out, err = docker.run(list(args))
    except (OSError, legacy.DockerPermError) as exc:
        raise HTTPException(503, str(exc)) from exc
    if args[0] == "logs":
        return out + err
    if code:
        raise HTTPException(409, err[:1500])
    return out


def find(cfg, sid):
    for s in cfg["services"]:
        if s["id"] == sid:
            return s
    raise HTTPException(404, "服务不存在")


def gpu_status():
    rows = legacy.gpu_info()
    if rows:
        return rows, ""
    try:
        check = subprocess.run(["nvidia-smi", "-L"], capture_output=True,
                               text=True, timeout=4)
        return [], (check.stderr or check.stdout or "未检测到 GPU").strip()[:300]
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], str(exc)


@app.get("/api/status")
def status():
    services = read()["services"]
    error = ""
    states = {}
    try:
        states = dict(line.split("\t", 1) for line in run("ps", "-a", "--format", "{{.Names}}\t{{.State}}").splitlines())
    except HTTPException as exc:
        error = exc.detail
    profiles = planner.load_profiles()
    for s in services:
        if s["kind"] in ("sglang", "vllm") and not s.get("cache_dir"):
            s["cache_dir"] = str(legacy.STORAGE_ROOT / "SGLang")
        key = legacy.find_profile_key(s, profiles)
        s.update(state=states.get(s["container"], "unknown" if error else "absent"),
                 online=legacy.port_open(s["port"]),
                 profile=key if key and profiles[key]["engine"] == s["kind"] else None)
    gpu, diagnostic = gpu_status()
    return dict(services=services, error=error, gpu=gpu, diagnostic=diagnostic, cards=planner.GPUS)


@app.post("/api/service")
def edit(data: dict):
    with lock:
        cfg = read()
        s = data["service"]
        if not isinstance(s, dict):
            raise HTTPException(400, "无效配置")
        sid = data.get("original")
        if sid:
            old = find(cfg, sid)
            if data.get("delete"):
                cfg["services"].remove(old)
                save(cfg)
                return
            if s["id"] != sid or old["kind"] != s["kind"]:
                raise HTTPException(400, "不能修改标识或引擎")
        if s.get("kind") not in builders or not all(isinstance(s.get(k), str) and re.fullmatch(
                r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", s[k]) for k in ("container", "id")):
            raise HTTPException(400, "请检查容器名和服务 ID")
        if not s.get("name") or not isinstance(s["port"], int) or not 1 <= s["port"] <= 65535 or not re.fullmatch(r"[\w][\w./:@-]*", s["image"]):
            raise HTTPException(400, "请检查名称、端口和镜像")
        if any(x["id"] != sid and any(x[k] == s[k] for k in ("id", "port", "container")) for x in cfg["services"]):
            raise HTTPException(409, "服务 ID、端口或容器名重复")
        if s["kind"] == "gateway":
            s["config_path"] = str(yaml_path)
        elif not re.fullmatch(r"[\w./:-]+", s.get("served_model_name", "")):
            raise HTTPException(400, "请检查模型别名")
        try:
            builders[s["kind"]](s)
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc
        if sid:
            old.update(s)
        else:
            cfg["services"].append(s)
        save(cfg)


@app.post("/api/action/{sid}/{action}")
def action(sid: str, action: str):
    with lock:
        cfg = read()
        s = find(cfg, sid)
        name = s["container"]
        if action == "logs":
            return run("logs", "--tail", "200", name)
        if action == "yaml" and s["kind"] == "gateway":
            content = legacy.gen_gateway_yaml(cfg)
            write(yaml_path, content)
            return content
        if action == "stop":
            return run("stop", name)
        cmd = builders[s["kind"]](s)
        if action == "command":
            return shlex.join(cmd)
        if action not in ("start", "restart", "rebuild"):
            raise HTTPException(400, "未知操作")
        exists = name in run("ps", "-a", "--format", "{{.Names}}").splitlines()
        if exists and action != "rebuild":
            return run(action, name)
        if s["kind"] == "gateway":
            if not yaml_path.exists():
                write(yaml_path, legacy.gen_gateway_yaml(cfg))
        elif not s.get("model_path"):
            raise HTTPException(400, "请先填写模型路径")
        if exists:
            run("rm", "-f", name)
        return run(*cmd[1:])


@app.post("/api/plan")
def plan(data: dict):
    with lock:
        cfg = read()
        profiles = {}
        if data.get("gpu") not in planner.GPUS or not isinstance(data.get("concs"), dict):
            raise HTTPException(400, "显卡或并发配置无效")
        for sid in data["concs"]:
            s = find(cfg, sid)
            bank = planner.load_profiles()
            key = legacy.find_profile_key(s, bank)
            if not key or bank[key]["engine"] != s["kind"] or type(data["concs"][sid]) is not int or not 1 <= data["concs"][sid] <= 4096:
                raise HTTPException(400, "档案或并发无效")
            profiles[sid] = bank[key]
        if not profiles or data["head"] < 0:
            raise HTTPException(400, "请选择模型并检查预留显存")
        args = (data["concs"], profiles, planner.GPUS[data["gpu"]][1], data["head"])
        if data.get("balanced"):
            # Largest common context cap that fits, respecting protected models.
            lo, hi = 0, max(p["native_context"] for p in profiles.values())
            while lo < hi:
                mid = (lo + hi + 1) // 2
                need = sum(planner.model_need(p, p["native_context"] if sid in data["protect"]
                           else min(mid, p["native_context"]), data["concs"][sid])[3]
                           for sid, p in profiles.items())
                if need <= args[2] - args[3]:
                    lo = mid
                else:
                    hi = mid - 1
            for sid, p in profiles.items():
                if sid not in data["protect"]:
                    profiles[sid] = dict(p, native_context=min(lo, p["native_context"]))
        result = planner.allocate(list(profiles), data["protect"], *args)
        for row in result["rows"]:
            p = profiles[row["model"]]
            row.update(weights=p["weights_gib"], overhead=p["overhead_gib"])
        if len(profiles) == 2 and not data.get("balanced"):
            result["frontier"] = planner.frontier_rows(list(profiles), *args)
        if data.get("apply") and result["feasible"]:
            for row in result["rows"]:
                s = find(cfg, row["model"])
                s["mem_fraction"] = str(row["fraction"])
                s["extra_args"] = legacy.merge_extra_args(s.get("extra_args", ""), row["flags"])
            save(cfg)
        return result


def query(sql, params=()):
    with closing(sqlite3.connect(root / "chat.db")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS chats(id TEXT PRIMARY KEY, body TEXT)")
        return db.execute(sql, params).fetchall()


@app.get("/api/chats")
def history():
    return [json.loads(row[0]) for row in query("SELECT body FROM chats ORDER BY rowid DESC")]


@app.post("/api/chats")
def persist(chat: dict):
    if chat.get("delete"):
        query("DELETE FROM chats WHERE id=?", (chat["id"],))
    else:
        query("INSERT OR REPLACE INTO chats VALUES (?,?)", (chat["id"], json.dumps(chat)))


class Chat(BaseModel):
    service: str
    model: str
    messages: list[dict[str, str]]
    temperature: float = Field(ge=0, le=2)
    top_p: float = Field(gt=0, le=1)
    max_tokens: int = Field(gt=0, le=131072)


def url(sid):
    return f"http://127.0.0.1:{find(read(), sid)['port']}/v1/"


@app.get("/api/models/{sid}")
async def models(sid: str):
    try:
        async with httpx.AsyncClient(trust_env=False) as client:
            response = await client.get(url(sid) + "models")
            response.raise_for_status()
            return [m["id"] for m in response.json()["data"]]
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise HTTPException(502, str(exc)) from exc


manager = scheduler.Scheduler(root, read, write, run, action, legacy.gpu_info, lock)
app.include_router(manager.router())
monitor = metrics.Monitor(root, manager)


@app.post("/api/chat")
async def chat(body: Chat):
    return await monitor.relay(url(body.service) + "chat/completions",
                               body.model_dump(exclude={"service"}) | {"stream": True},
                               body.service, web=True)


app.include_router(monitor.router(read))
app.include_router(catalog.router(root, read))

app.mount("/", StaticFiles(directory=Path(__file__).parent / "dist", html=True))
