"""Public model discovery, resumable downloads and read-only cache inventory."""
import hashlib
import json
import os
from storage_paths import STORAGE_ROOT
import queue
import re
import shutil
import threading
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import httpx
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

Source = Literal["hf", "ms"]
HOST = {"hf": "https://huggingface.co", "ms": "https://modelscope.cn"}
REPO = r"^[A-Za-z0-9][\w.-]*/[A-Za-z0-9][\w.-]*$"


class Model(BaseModel):
    source: Source
    repo: str = Field(pattern=REPO, max_length=200)

    @property
    def key(self):
        return hashlib.sha256(f"{self.source}/{self.repo}".encode()).hexdigest()[:20]


def fetch(url, **params):
    try:
        res = httpx.get(url, params=params, timeout=20, follow_redirects=True)
        res.raise_for_status()
        return res.json()
    except (ValueError, httpx.HTTPError) as exc:
        raise HTTPException(502, f"模型站点请求失败，检查网络和仓库权限。{exc}") from exc


def search(source: Source, q: str = Query(min_length=1, max_length=150)):
    url = HOST[source] + ("/api/models" if source == "hf" else "/openapi/v1/models")
    params = {"search": q.strip(), "limit": 30}
    if source == "hf":
        params["expand"] = ["lastModified", "downloads", "pipeline_tag", "tags"]
    data = fetch(url, **params)
    if source == "ms":
        data = data.get("data", {}).get("models", [])
    if re.fullmatch(REPO, q.strip()) and not any(m["id"].lower() == q.strip().lower() for m in data):
        data.insert(0, {"id": q.strip(), "pipeline_tag": "按仓库 ID 直接查询"})
    return [dict(repo=m["id"], downloads=m.get("downloads"), size=m.get("file_size"),
                 updated_at=m.get("lastModified") or m.get("last_modified"),
                 tags=m.get("tags", []), task=m.get("pipeline_tag") or ", ".join(m.get("tasks") or []))
            for m in data if re.fullmatch(REPO, m.get("id", ""))]


def manifest(model: Model):
    repo, src = model.repo, model.source
    api = f"{HOST[src]}/api/v1/models/{repo}"
    if src == "hf":
        data = fetch(f"{HOST[src]}/api/models/{repo}", blobs="true")
        if not data.get("sha") or not data.get("siblings"):
            raise HTTPException(422, "缺少模型版本或仓库文件列表")
        revision = data["sha"]
        rows = [(f["rfilename"], f.get("size"), (f.get("lfs") or {}).get("sha256"))
                for f in data["siblings"]]
    else:
        data = fetch(api + "/repo/files", Revision="master", Recursive="true")
        revision = "master"
        rows = [(f["Path"], f["Size"], f.get("Sha256")) for f in (data.get("Data") or {}).get("Files", [])
                if f["Type"] == "blob"]
    # Only the root Transformers variant. Never interpret remote paths as directories.
    files = [dict(name=n, size=size, sha=sha) for n, size, sha in rows
             if re.fullmatch(r"[\w-][\w. +-]*", n) and n.lower().endswith(
                 (".json", ".txt", ".model", ".jinja", ".tiktoken", ".py", ".safetensors"))]
    names = {f["name"] for f in files}
    if "config.json" not in names or not any(n.endswith(".safetensors") for n in names):
        raise HTTPException(422, "当前仅支持根目录含 config.json 和 Safetensors 权重的模型")
    if any(not isinstance(f["size"], int) or f["size"] < 0 for f in files):
        raise HTTPException(422, "仓库缺少文件大小，无法安全续传")
    return dict(revision=revision, files=files, total=sum(f["size"] for f in files))


def inventory(path):
    try:
        weights = list(path.glob("*.safetensors"))
        index = path / "model.safetensors.index.json"
        if index.exists():
            required = set(json.loads(index.read_text())["weight_map"].values())
            if not required.issubset({f.name for f in weights}):
                return None
        if weights and (path / "config.json").is_file() and all(f.stat().st_size for f in weights):
            return sum(f.stat().st_size for f in weights)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def scan(services):
    roots = {Path(s.get("cache_dir") or (str(STORAGE_ROOT / "vLLM") if s["kind"] == "vllm" else str(STORAGE_ROOT / "SGLang")))
             for s in services if s["kind"] != "gateway"}
    roots.update([STORAGE_ROOT / "SGLang", STORAGE_ROOT / "vLLM", Path.home() / ".cache/huggingface"])
    for root in sorted(roots):
        for path in sorted(root.glob("hub/models--*/snapshots/*")):
            size = inventory(path)
            if size:
                yield dict(repo=path.parents[1].name[8:].replace("--", "/"), size=size,
                           revision=path.name, source="cache", cache=str(root),
                           model_path="/root/.cache/huggingface/" + str(path.relative_to(root)))


class Paused(Exception):
    pass


def transfer(client, url, path, file, update):
    size = file["size"]
    offset = path.stat().st_size if path.exists() else 0
    if offset > size:
        path.unlink()
        offset = 0
    if offset < size:
        headers = {"Range": f"bytes={offset}-", "Accept-Encoding": "identity"}
        with client.stream("GET", url, headers=headers) as res:
            res.raise_for_status()
            if res.status_code == 200:
                offset = 0
            elif res.status_code != 206 or not res.headers.get("Content-Range", "").startswith(f"bytes {offset}-"):
                raise ValueError("续传区间无效")
            with path.open("ab" if offset else "wb") as out:
                for chunk in res.iter_bytes(1024 * 512):
                    offset += len(chunk)
                    if offset > size:
                        raise ValueError("远端文件大小已变更")
                    out.write(chunk)
                    update(offset)
    elif size == 0:
        path.touch()
    if offset != size:
        raise ValueError("文件传输中断，可点击继续")
    if file.get("sha"):
        digest = hashlib.sha256()
        with path.open("rb") as inp:
            while chunk := inp.read(4 * 1024 * 1024):
                digest.update(chunk)
                update(size)
        if digest.hexdigest() != file["sha"].lower():
            path.unlink()
            raise ValueError("文件校验不通过，请重试")


class Downloads:
    def __init__(self, folder):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self.jobs = {}
        self.queue = queue.Queue()
        for file in folder.glob("*.json"):
            if not re.fullmatch("[a-f0-9]{20}", file.stem):
                continue
            job = json.loads(file.read_text())
            if job["key"] != file.stem:
                continue
            if job["state"] in ("running", "waiting", "pausing"):
                job["state"] = "paused"
                base = folder / file.stem
                job["done"] = sum(f.stat().st_size for f in base.iterdir()
                                  if f.is_file()) if base.exists() else 0
            self.jobs[file.stem] = job
        threading.Thread(target=self.worker, daemon=True).start()

    def save(self, job, state):
        job["state"] = state
        tmp = self.folder / (job["key"] + ".tmp")
        tmp.write_text(json.dumps(job))
        tmp.replace(tmp.with_suffix(".json"))

    def submit(self, model: Model, total: int, revision: str):
        info = manifest(model)
        if info["total"] != total or info["revision"] != revision:
            raise HTTPException(409, "仓库已更新，请重新预览")
        with self.lock:
            key = model.key
            if key in self.jobs:
                raise HTTPException(409, "已存在，请查看下载中心")
            reserved = sum(max(0, j["total"] - j["done"]) for j in self.jobs.values()
                           if j["state"] in ("running", "waiting"))
            if shutil.disk_usage(self.folder).free < total + reserved:
                raise HTTPException(409, "磁盘可用空间不足")
            job = dict(**model.model_dump(), **info, key=key, done=0, error="", current="")
            self.jobs[key] = job
            self.save(job, "waiting")
            self.queue.put(key)

    def control(self, key: str, action: Literal["pause", "resume"]):
        with self.lock:
            job = self.jobs.get(key)
            if not job:
                raise HTTPException(404, "任务不存在")
            if action == "pause" and job["state"] in ("waiting", "running"):
                self.save(job, "paused" if job["state"] == "waiting" else "pausing")
            elif action == "resume" and job["state"] in ("paused", "error"):
                job["error"] = ""
                self.save(job, "waiting")
                self.queue.put(key)
            else:
                raise HTTPException(409, "任务状态已变化")

    def worker(self):
        while True:
            key = self.queue.get()
            with self.lock:
                job = self.jobs[key]
                if job["state"] != "waiting":
                    continue
                self.save(job, "running")
            try:
                self.download(job)
            except Paused:
                with self.lock:
                    self.save(job, "paused")
            except Exception as exc:
                with self.lock:
                    job["error"] = str(exc).split("https://")[0][:240] or "下载失败"
                    self.save(job, "error")
            else:
                with self.lock:
                    self.save(job, "done")

    def download(self, job):
        base = self.folder / job["key"]
        base.mkdir(exist_ok=True)
        completed = 0

        def update(offset):
            with self.lock:
                job["done"] = completed + offset
                if job["state"] == "pausing":
                    raise Paused

        with httpx.Client(follow_redirects=True, timeout=45) as client:
            for file in job["files"]:
                name = file["name"]
                job["current"] = name
                dest = base / name
                if not dest.exists() or dest.stat().st_size != file["size"]:
                    prefix = HOST[job["source"]] + ("/models/" if job["source"] == "ms" else "/")
                    url = prefix + job["repo"] + "/resolve/" + job["revision"] + "/" + quote(name)
                    partial = base / ("." + name + ".part")
                    update(partial.stat().st_size if partial.exists() else 0)
                    transfer(client, url, partial, file, update)
                    partial.replace(dest)
                completed += file["size"]
                update(0)
        if not inventory(base):
            raise ValueError("缺少模型配置或权重分片")

    def status(self):
        with self.lock:
            return [{k: v for k, v in job.items() if k != "files"} for job in self.jobs.values()]


def router(root, read):
    default = STORAGE_ROOT / "llm-ctl-models" if os.access(STORAGE_ROOT, os.W_OK) else root / "models"
    downloads = Downloads(Path(os.environ.get("LLM_MODEL_DIR", default)).resolve())
    routes = APIRouter(prefix="/api")
    routes.get("/search")(search)
    routes.post("/preview")(manifest)
    routes.post("/downloads")(downloads.submit)
    routes.get("/downloads")(downloads.status)
    routes.post("/downloads/{key}/{action}")(downloads.control)

    @routes.get("/library")
    def library():
        models = list(scan(read()["services"]))
        for job in downloads.status():
            path = downloads.folder / job["key"]
            if job["state"] == "done" and (size := inventory(path)):
                models.append(dict(repo=job["repo"], source=job["source"], revision=job["revision"],
                                   cache=str(path), size=size,
                                   model_path="/root/.cache/huggingface"))
        return dict(models=models, folder=str(downloads.folder), free=shutil.disk_usage(downloads.folder).free)

    return routes
