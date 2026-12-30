#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LLM 服务控制台 —— 多引擎 LLM 部署图形化管理面板
纯 Python 标准库 (tkinter)，零依赖。
功能：GPU 监控 / 服务启停 / 参数设置 / 命令预览 / 日志跟随 / 网关配置生成 / 聊天测试
"""
import json
import os
from storage_paths import STORAGE_ROOT
import queue
import shlex
import socket
import subprocess
import threading
import time
import tkinter as tk
import urllib.request
from tkinter import messagebox, ttk

import planner  # 智能容量规划器(同目录模块; PyInstaller 会自动打包)

CONFIG_DIR = os.path.expanduser("~/.config/llm-ctl")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
LOG_PATH = os.path.join(CONFIG_DIR, "app.log")


def alog(msg):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%m-%d %H:%M:%S"), msg))
    except Exception:
        pass

DEFAULT_CONFIG = {
    "services": [
        {
            "id": "qwen4",
            "kind": "sglang",
            "name": "Qwen4 主力模型",
            "container": "sglang-qwen4",
            "image": "lmsysorg/sglang:latest",
            "port": 30001,
            "model_path": "nvidia/Qwen4-35B-A3B-NVFP4",
            "served_model_name": "qwen4-35b-a3b",
            "mem_fraction": "0.56",
            "tp": "1",
            "kv_cache_dtype": "fp8_e4m3",
            "gpus": "",
            "extra_args": "--trust-remote-code --reasoning-parser qwen4 --tool-call-parser qwen4 --chunked-prefill-size 4096 --context-length 1048576",
        },
        {
            "id": "coder",
            "kind": "sglang",
            "name": "代码/数学模型",
            "container": "sglang-coder",
            "image": "lmsysorg/sglang:latest",
            "port": 30002,
            "model_path": "",
            "served_model_name": "muse-coder",
            "mem_fraction": "0.32",
            "tp": "1",
            "kv_cache_dtype": "fp8_e4m3",
            "gpus": "",
            "extra_args": "--trust-remote-code",
        },
        {
            "id": "gateway",
            "kind": "gateway",
            "name": "LiteLLM 统一网关",
            "container": "llm-gateway",
            "image": "ghcr.io/berriai/litellm:main-latest",
            "port": 11434,
            "config_path": str(STORAGE_ROOT / "SGLang/litellm_config.yaml"),
        },
    ]
}


# ---------------------------------------------------------------- docker 封装
class DockerPermError(Exception):
    pass


class Docker:
    def __init__(self):
        self._pw = None      # 本次会话的 sudo 密码（仅存内存）
        self._use_sudo = False

    def set_password(self, pw):
        self._pw = pw
        self._use_sudo = pw is not None

    def run(self, args, timeout=180):
        """返回 (returncode, stdout, stderr)。args 是 docker 的子命令参数。"""
        cmd = (["sudo", "-S", "-p", ""] if self._use_sudo else []) + ["docker"] + args
        stdin_data = (self._pw + "\n").encode() if self._use_sudo else None
        alog("docker %s (sudo=%s)" % (" ".join(args[:3]), self._use_sudo))
        try:
            p = subprocess.run(cmd, input=stdin_data, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            alog("docker TIMEOUT: %s" % " ".join(args[:3]))
            return 124, "", "命令超时"
        out, err = p.stdout.decode(errors="replace"), p.stderr.decode(errors="replace")
        if p.returncode != 0 and "permission denied" in err.lower() and "docker.sock" in err.lower():
            alog("docker PERM-DENIED: %s" % err.strip()[:200])
            raise DockerPermError(err)
        if p.returncode != 0:
            alog("docker rc=%d err=%s" % (p.returncode, err.strip()[:300]))
        return p.returncode, out, err

    def available(self):
        rc, _, _ = self.run(["ps"], timeout=15)
        return rc == 0

    def containers(self):
        """返回 {name: (status_short, image)}"""
        rc, out, _ = self.run(["ps", "-a", "--format", "{{.Names}}\t{{.Status}}\t{{.Image}}"], timeout=15)
        result = {}
        if rc == 0:
            for line in out.strip().splitlines():
                parts = line.split("\t")
                if len(parts) >= 2:
                    name = parts[0].strip()
                    status = parts[1].strip()
                    image = parts[2].strip() if len(parts) > 2 else ""
                    result[name] = (status, image)
        return result


# ---------------------------------------------------------------- 工具函数
def port_open(port, host="127.0.0.1", timeout=0.6):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def gpu_info():
    """返回 [(index, name, mem_used, mem_total, util)]"""
    try:
        p = subprocess.run(
            ["nvidia-smi", "--query-gpu=index,name,memory.used,memory.total,utilization.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, timeout=8)
        rows = []
        for line in p.stdout.decode().strip().splitlines():
            f = [x.strip() for x in line.split(",")]
            if len(f) >= 5:
                rows.append((int(f[0]), f[1], int(f[2]), int(f[3]), int(f[4])))
        return rows
    except Exception:
        return []


def load_config():
    os.makedirs(CONFIG_DIR, exist_ok=True)
    if not os.path.exists(CONFIG_PATH):
        save_config(DEFAULT_CONFIG)
        return json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return json.loads(json.dumps(DEFAULT_CONFIG))


def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def build_sglang_command(svc):
    args = ["run", "-d", "--gpus", "all" if not svc.get("gpus") else '"device=%s"' % svc["gpus"],
            "--name", svc["container"],
            "--shm-size", svc.get("shm", "16g"), "--ipc=host",
            "-p", "127.0.0.1:%d:%d" % (svc["port"], svc["port"]),
            "-v", "%s:/root/.cache/huggingface" % (svc.get("cache_dir") or str(STORAGE_ROOT / "SGLang")),
            "-e", "HF_ENDPOINT=https://hf-mirror.com"]
    for _tok in shlex.split(svc.get("env", "") or ""):
        args += ["-e", _tok]
    args += [svc["image"]] + shlex.split(svc.get("entrypoint", "").strip() or "sglang serve") + [
            "--model-path", svc["model_path"],
            "--served-model-name", svc["served_model_name"],
            "--tp", svc.get("tp", "1"),
            "--mem-fraction-static", svc.get("mem_fraction", "0.5")]
    if svc.get("kv_cache_dtype"):
        args += ["--kv-cache-dtype", svc["kv_cache_dtype"]]
    args += ["--host", "0.0.0.0", "--port", str(svc["port"])]
    extra = svc.get("extra_args", "").strip()
    if extra:
        args += shlex.split(extra)
    if "--enable-metrics" not in args:
        args.append("--enable-metrics")
    return ["docker"] + args


def build_vllm_command(svc):
    args = ["run", "-d", "--gpus", "all" if not svc.get("gpus") else '"device=%s"' % svc["gpus"],
            "--name", svc["container"],
            "--shm-size", svc.get("shm", "16g"), "--ipc=host",
            "-p", "127.0.0.1:%d:%d" % (svc["port"], svc["port"]),
            "-v", "%s:/root/.cache/huggingface" % (svc.get("cache_dir") or str(STORAGE_ROOT / "SGLang")),
            "-e", "HF_ENDPOINT=https://hf-mirror.com"]
    for _tok in shlex.split(svc.get("env", "") or ""):
        args += ["-e", _tok]
    args += [svc["image"]]
    args += shlex.split(svc.get("entrypoint", "").strip())
    args += ["--model", svc["model_path"],
             "--served-model-name", svc["served_model_name"],
             "--gpu-memory-utilization", svc.get("mem_fraction", "0.4"),
             "--host", "0.0.0.0", "--port", str(svc["port"])]
    extra = svc.get("extra_args", "").strip()
    if extra:
        args += shlex.split(extra)
    return ["docker"] + args


def build_gateway_command(svc):
    cfg_path = svc.get("config_path", str(STORAGE_ROOT / "SGLang/litellm_config.yaml"))
    return ["docker", "run", "-d", "--name", svc["container"], "--network", "host",
            "-v", "%s:/app/config.yaml" % cfg_path,
            svc["image"], "--config", "/app/config.yaml",
            "--host", "0.0.0.0", "--port", str(svc["port"])]


def gen_gateway_yaml(cfg):
    lines = ["model_list:"]
    for svc in cfg["services"]:
        if svc["kind"] not in ("sglang", "vllm"):
            continue
        if not svc.get("served_model_name"):
            continue
        lines.append("  - model_name: %s" % svc["served_model_name"])
        if svc["kind"] == "sglang" and svc.get("model_path") == "nvidia/Qwen4-35B-A3B-NVFP4":
            args = shlex.split(svc.get("extra_args") or "")
            flags = {}
            for i, arg in enumerate(args):
                key, sep, value = arg.partition("=")
                if key in ("--context-length", "--reasoning-parser"):
                    flags[key] = value if sep else (args[i + 1] if i + 1 < len(args) else "")
            info = []
            ctx = flags.get("--context-length", "")
            if ctx.isdecimal() and int(ctx) > 0:
                info.extend([f"      max_input_tokens: {int(ctx)}",
                             f"      max_output_tokens: {int(ctx)}"])
            if flags.get("--reasoning-parser") == "qwen4":
                info.append("      supports_reasoning: true")
            if info:
                lines.extend(["    model_info:", *info])
        lines += [
            "    litellm_params:",
            "      model: openai/%s" % svc["served_model_name"],
            "      api_base: http://127.0.0.1:%d/v1" % svc["port"],
            "      api_key: EMPTY",
        ]
    lines += ["litellm_settings:", "  request_timeout: 300",
              "router_settings:", "  timeout: 300", "  stream_timeout: 300"]
    lines += ["general_settings:", "  dangerously_permit_weak_or_unset_master_key: true"]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- 主界面
# ---------- 智能容量规划 ----------
MANAGED_CTX_FLAGS = ("--context-length", "--max-model-len", "--max-running-requests",
                     "--max-num-seqs", "--max-mamba-cache-size")


def merge_extra_args(old, flags_str):
    """把规划器输出的参数合并进 extra_args: 受管参数替换旧值, 其余保留"""
    toks = shlex.split(old or "")
    kept, i = [], 0
    while i < len(toks):
        t = toks[i]
        if t.partition("=")[0] in MANAGED_CTX_FLAGS and "=" in t:
            i += 1
            continue
        if t in MANAGED_CTX_FLAGS:
            i += 1
            if i < len(toks) and not toks[i].startswith("--"):
                i += 1  # 跳过该参数的值
            continue
        kept.append(t)
        i += 1
    return shlex.join(kept + shlex.split(flags_str))


def find_profile_key(svc, profiles):
    """服务卡片 → 规划器档案键: id 精确 > served_model_name 匹配 > model_id 尾段匹配"""
    if svc.get("id") in profiles:
        return svc["id"]
    sn = svc.get("served_model_name") or ""
    mp = (svc.get("model_path") or "").rstrip("/")
    for k, p in profiles.items():
        if sn and p.get("served_model_name") == sn:
            return k
        mid = (p.get("model_id") or "").rstrip("/")
        if mid and mp and mid.split("/")[-1] == mp.split("/")[-1]:
            return k
    return None


class PlannerWindow(tk.Toplevel):
    """智能容量规划: 拖余量滑块实时算显存, 方案一键写回服务卡片"""

    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.title("智能容量规划器")
        self.geometry("880x700")
        self.transient(master)
        self.profiles = planner.load_profiles()
        self.plan = None

        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="GPU:").pack(side="left")
        self.gpu_var = tk.StringVar(value=list(planner.GPUS)[0])
        cb = ttk.Combobox(top, textvariable=self.gpu_var, values=list(planner.GPUS),
                          state="readonly", width=11)
        cb.pack(side="left", padx=(4, 14))
        cb.bind("<<ComboboxSelected>>", lambda e: self._recalc())

        ttk.Label(top, text="显存余量:").pack(side="left")
        self.head_var = tk.DoubleVar(value=6.0)
        self.head_lbl = ttk.Label(top, text="6.0 GiB", width=8)
        self.head_lbl.pack(side="left", padx=2)
        ttk.Scale(top, from_=0, to=20, orient="horizontal", length=280,
                  variable=self.head_var, command=self._on_scale).pack(side="left", padx=4)
        self.budget_lbl = ttk.Label(top, text="", foreground="#070")
        self.budget_lbl.pack(side="left", padx=10)

        mid = ttk.LabelFrame(self, padding=6,
                             text="参与规划的模型 — 勾选=保原生上下文; 不勾=按剩余预算自动挤压")
        mid.pack(fill="x", padx=8, pady=2)
        self.rows = []
        for svc in app.cfg.get("services", []):
            if svc.get("kind") not in ("sglang", "vllm"):
                continue
            key = find_profile_key(svc, self.profiles)
            prof = self.profiles.get(key) if key else None
            fr = ttk.Frame(mid)
            fr.pack(fill="x", pady=2)
            var = tk.BooleanVar(value=bool(prof))
            ttk.Checkbutton(fr, variable=var, command=self._recalc).pack(side="left")
            if prof:
                label = "%s · %s" % (key, svc.get("name", ""))
            else:
                label = "%s — ⚠ 无档案, 无法规划" % svc.get("name", svc.get("id", "?"))
            ttk.Label(fr, text=label, width=46, anchor="w").pack(side="left")
            conc = tk.IntVar(value=self._default_conc(svc))
            sp = ttk.Spinbox(fr, from_=1, to=64, textvariable=conc, width=4, command=self._recalc)
            sp.pack(side="left", padx=4)
            sp.bind("<Return>", lambda e: self._recalc())
            ttk.Label(fr, text="并发").pack(side="left")
            badge = ttk.Label(fr, text="", width=18, anchor="e")
            badge.pack(side="right", padx=8)
            if prof:
                badge.config(text="✓ 实测" if prof.get("verified") else "⚠ 估算·待校正",
                             foreground="#070" if prof.get("verified") else "#a60")
            self.rows.append({"svc": svc, "key": key, "prof": prof,
                              "checked": var, "conc": conc})

        self.preview = tk.Text(self, height=13, wrap="word", bg="#1e1e1e", fg="#ddd",
                               font=("Monospace", 9), state="disabled")
        self.preview.pack(fill="both", expand=True, padx=8, pady=4)
        self.fr_txt = tk.Text(self, height=7, wrap="none", bg="#1e1e1e", fg="#9cf",
                              font=("Monospace", 9), state="disabled")
        self.fr_txt.pack(fill="x", padx=8)

        bottom = ttk.Frame(self, padding=8)
        bottom.pack(fill="x")
        self.apply_btn = ttk.Button(bottom, text="应用到配置(写入卡片)", command=self._apply)
        self.apply_btn.pack(side="left")
        ttk.Button(bottom, text="关闭", command=self.destroy).pack(side="left", padx=6)
        self.result_lbl = ttk.Label(bottom, text="", foreground="#a60")
        self.result_lbl.pack(side="left", padx=12)
        self._recalc()

    def _default_conc(self, svc):
        toks = shlex.split(svc.get("extra_args", "") or "")
        for flag in ("--max-running-requests", "--max-num-seqs"):
            if flag in toks:
                i = toks.index(flag)
                if i + 1 < len(toks) and toks[i + 1].isdigit():
                    return int(toks[i + 1])
        return 13 if svc.get("kind") == "sglang" else 16

    def _on_scale(self, _v):
        self.head_lbl.config(text="%.1f GiB" % float(self.head_var.get()))
        self._recalc()

    def _set_text(self, widget, lines):
        widget.config(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", "\n".join(lines))
        widget.config(state="disabled")

    def _recalc(self):
        gpu_name, gpu_gib = planner.GPUS[self.gpu_var.get()]
        head = float(self.head_var.get())
        self.budget_lbl.config(text="可用预算 %.1f GiB" % (gpu_gib - head))
        mapped = [r for r in self.rows if r["prof"]]
        order = [r["key"] for r in mapped]
        concs = {r["key"]: max(1, int(r["conc"].get())) for r in mapped}
        protect = {r["key"] for r in mapped if r["checked"].get()}
        lines = ["GPU %s · 总量 %.1f GiB · 余量 %.1f GiB · 预算 %.1f GiB" % (gpu_name, gpu_gib, head, gpu_gib - head), ""]
        if not order:
            lines.append("⚠ 没有可规划的模型卡片(需要 sglang/vllm 卡片且档案可匹配)")
            self._set_text(self.preview, lines)
            self._set_text(self.fr_txt, [])
            self.plan = None
            self.apply_btn.config(state="disabled")
            self.result_lbl.config(text="")
            return
        plan = planner.allocate(order, protect, concs, self.profiles, gpu_gib, head)
        self.plan = plan
        for r in plan["rows"]:
            if r["ctx"] <= 0:
                lines.append("× %-9s 预算耗尽 — 权重(%0.1f GiB)都放不下" % (r["model"], r["fixed_gib"]))
                continue
            v = "" if r["verified"] else "  ⚠ 估算"
            lines.append("%-9s [%-6s] ctx %10s  conc %3d  fraction %.3f  显存≈%5.1f GiB%s"
                         % (r["model"], r["engine"], format(r["ctx"], ","), r["conc"],
                            r["fraction"], r["total_gib"], v))
            lines.append("           mem_fraction=%s  %s" % (r["fraction"], r["flags"]))
        lines.append("")
        for n in plan["notes"]:
            lines.append("· " + n)
        lines.append("合计 %.1f / 预算 %.1f GiB" % (plan["used_gib"], plan["avail_gib"]))
        self._set_text(self.preview, lines)
        if len(order) == 2:
            fr_lines = ["权衡前沿: 给 %s 的上下文 → 剩余给 %s 的最大上下文"
                        % (order[1], order[0])]
            for ctx_b, ctx_a, note in planner.frontier_rows(order, concs, self.profiles, gpu_gib, head):
                fr_lines.append("  %12s → %12s  %s"
                                % (format(ctx_b, ","), format(ctx_a, ","),
                                   note.replace("✅", "√").replace("⛔", "×")))
            self._set_text(self.fr_txt, fr_lines)
        else:
            self._set_text(self.fr_txt, ["(权衡前沿需要恰好两个可规划模型)"])
        ok = plan["feasible"]
        self.apply_btn.config(state="normal" if ok else "disabled")
        self.result_lbl.config(text="√ 可行" if ok else "× 不可行 — 见缺口说明",
                               foreground="#070" if ok else "#c00")

    def _apply(self):
        if not self.plan or not self.plan["feasible"]:
            return
        changed = []
        for r in self.plan["rows"]:
            if r["ctx"] <= 0:
                continue
            row = next((x for x in self.rows if x["key"] == r["model"]), None)
            if not row:
                continue
            svc = row["svc"]
            svc["mem_fraction"] = str(r["fraction"])
            svc["extra_args"] = merge_extra_args(svc.get("extra_args", ""), r["flags"])
            changed.append(svc.get("name") or svc["id"])
        save_config(self.app.cfg)
        msg = "方案已应用到 %s — 重建容器后生效; 启动后请核对日志实际值" % ", ".join(changed)
        alog(msg)
        self.app.status(msg)
        self.result_lbl.config(text="√ 已应用", foreground="#070")


class App(tk.Tk):
    POLL_MS = 4000

    def __init__(self):
        super().__init__(className="llm-ctl")
        self.title("LLM 服务控制台 — 多引擎部署管理")
        self.geometry("980x640")
        self.cfg = load_config()
        self.docker = Docker()
        self.ui_queue = queue.Queue()
        self._stop = threading.Event()
        self._log_windows = set()
        self.cards = {}

        self._build_ui()
        self.after(100, self._drain_queue)
        self.after(500, self._poll_once)
        self.after(self.POLL_MS, self._poll_loop)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        threading.Thread(target=self._check_docker_perm, daemon=True).start()

    # ---------- UI 构建 ----------
    def _build_ui(self):
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        self.perm_banner = ttk.Label(top, text="", foreground="#a60", wraplength=940, justify="left")
        self.perm_banner.pack(fill="x")

        self.gpu_frame = ttk.LabelFrame(self, text="GPU 状态", padding=6)
        self.gpu_frame.pack(fill="x", padx=8, pady=4)
        self.gpu_canvas = tk.Canvas(self.gpu_frame, height=110, bg="#1e1e1e", highlightthickness=0)
        self.gpu_canvas.pack(fill="x")

        mid = ttk.Frame(self)
        mid.pack(fill="both", expand=True, padx=8)
        self.nb = ttk.Notebook(mid)
        self.nb.pack(fill="both", expand=True)
        self.tab_frames = {}
        self.tab_labels = {"sglang": "SGLang 引擎", "vllm": "vLLM 引擎", "gateway": "统一网关"}
        for kind in ("sglang", "vllm", "gateway"):
            fr = ttk.Frame(self.nb, padding=6)
            self.nb.add(fr, text=self.tab_labels[kind])
            self.tab_frames[kind] = fr
            if kind != "gateway":
                ttk.Button(fr, text="+ 添加新 %s 模型卡片" % self.tab_labels[kind],
                           command=lambda k=kind: self.add_service(k)).pack(side="bottom", pady=6)
        for svc in self.cfg["services"]:
            parent = self.tab_frames.get(svc.get("kind", "sglang"), self.tab_frames["sglang"])
            self.cards[svc["id"]] = self._make_card(parent, svc)

        bottom = ttk.Frame(self)
        bottom.pack(fill="x", padx=8, pady=6)
        ttk.Button(bottom, text="一键全部启动", command=self.start_all).pack(side="left", padx=4)
        ttk.Button(bottom, text="全部停止", command=self.stop_all).pack(side="left", padx=4)
        ttk.Button(bottom, text="刷新状态", command=self._poll_once).pack(side="left", padx=4)
        ttk.Button(bottom, text="授权 Docker…", command=self.ask_docker_pw).pack(side="left", padx=4)
        ttk.Button(bottom, text="生成网关配置 yaml", command=self.gen_gateway).pack(side="left", padx=4)
        ttk.Button(bottom, text="容量规划…", command=self.open_planner).pack(side="left", padx=4)
        ttk.Button(bottom, text="聊天测试…", command=self.open_chat).pack(side="right", padx=4)
        ttk.Button(bottom, text="打开配置文件目录", command=self.open_cfg_dir).pack(side="right", padx=4)

        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(self, textvariable=self.status_var, anchor="w", padding=(8, 2)).pack(fill="x")

    def _make_card(self, parent, svc):
        f = ttk.LabelFrame(parent, text=svc["name"], padding=6)
        f.pack(fill="x", pady=4)
        status = ttk.Label(f, text="…", width=22, font=("Mono", 10))
        status.grid(row=0, column=0, sticky="w")
        info = ttk.Label(f, text="", foreground="#666")
        info.grid(row=1, column=0, columnspan=6, sticky="w")

        btns = [("启动", lambda s=svc: self.start_service(s)),
                ("停止", lambda s=svc: self.stop_service(s)),
                ("重启", lambda s=svc: self.restart_service(s)),
                ("日志", lambda s=svc: self.open_logs(s)),
                ("查看命令", lambda s=svc: self.preview_cmd(s)),
                ("删除", lambda s=svc: self.remove_service(s)),
                ("设置", lambda s=svc: self.edit_service(s))]
        for i, (label, cmd) in enumerate(btns):
            ttk.Button(f, text=label, width=7, command=cmd).grid(row=0, column=1 + i, padx=2)
        return {"frame": f, "status": status, "info": info}

    # ---------- 线程安全 UI 更新 ----------
    def ui(self, fn):
        self.ui_queue.put(fn)

    def _drain_queue(self):
        try:
            # Bound each batch so continuous log traffic cannot starve window events.
            for _ in range(100):
                fn = self.ui_queue.get_nowait()
                try:
                    fn()
                except Exception:
                    pass
        except queue.Empty:
            pass
        self.after(100, self._drain_queue)

    def status(self, msg):
        self.ui(lambda: self.status_var.set(msg))

    # ---------- docker 权限 ----------
    def _check_docker_perm(self):
        try:
            self.docker.containers()
            ok = True
        except DockerPermError:
            ok = False
        self.ui(lambda: self._show_perm_banner(ok))

    def _show_perm_banner(self, ok):
        if ok:
            self.perm_banner.config(text="")
            return
        self.perm_banner.config(
            text="⚠ 当前用户无法直接访问 Docker —— 点击本行文字（或下方「授权 Docker…」按钮）"
                 "输入一次 sudo 密码，本会话内有效；永久解决请在终端执行: "
                 "sudo usermod -aG docker $USER 然后注销重登。")
        self.perm_banner.configure(cursor="hand2")
        self.perm_banner.bind("<Button-1>", lambda e: self.ask_docker_pw())

    def ask_docker_pw(self):
        from tkinter import simpledialog
        alog("perm-dialog opening")
        pw = simpledialog.askstring("Docker 权限", "输入 sudo 密码（仅保存在本程序内存中）:",
                                    show="*", parent=self)
        alog("perm-dialog result: %s" % ("password-entered" if pw else "cancelled-or-empty"))
        if pw:
            self.docker.set_password(pw)

            def verify():
                try:
                    self.docker.containers()
                    alog("verify: OK, docker accessible")
                    self.ui(lambda: self.perm_banner.config(text=""))
                    self.ui(self._poll_once)
                except DockerPermError:
                    alog("verify: FAILED (wrong password or not sudoers)")
                    self.ui(lambda: messagebox.showerror("失败", "密码不正确或用户不在 sudoers 中"))
                except Exception as e:
                    alog("verify: ERROR %s" % e)
                    self.ui(lambda: messagebox.showerror("失败", str(e)))
            threading.Thread(target=verify, daemon=True).start()

    # ---------- 轮询 ----------
    def _poll_loop(self):
        if not self._stop.is_set():
            self._poll_once()
            self.after(self.POLL_MS, self._poll_loop)

    def _poll_once(self):
        threading.Thread(target=self._poll_worker, daemon=True).start()

    def _poll_worker(self):
        gpus = gpu_info()
        self.ui(lambda: self._draw_gpus(gpus))
        try:
            conts = self.docker.containers()
            perm_ok = True
        except DockerPermError:
            conts, perm_ok = {}, False
        except Exception as e:
            alog("poll-worker ERROR: %r" % e)
            conts, perm_ok = {}, False
        states = {}
        for svc in self.cfg["services"]:
            name = svc["container"]
            cstate = conts.get(name)
            if cstate and cstate[0].startswith("Up"):
                st = "running"
            elif cstate:
                st = "exited"
            else:
                st = "missing"
            states[svc["id"]] = (st, port_open(svc["port"]))
        self.ui(lambda: self._update_cards(states, perm_ok))

    def _draw_gpus(self, gpus):
        c = self.gpu_canvas
        c.delete("all")
        if not gpus:
            c.create_text(480, 55, text="无法读取 nvidia-smi", fill="#aaa")
            return
        w = max(c.winfo_width(), 900)
        row_h = 34
        for i, (idx, name, used, total, util) in enumerate(gpus):
            y = 12 + i * row_h
            short = name.replace("NVIDIA GeForce", "").replace("NVIDIA ", "").strip()
            c.create_text(10, y + 9, anchor="w", fill="#eee",
                          text="GPU%d %s" % (idx, short[:34]))
            bar_x, bar_w = 260, w - 400
            c.create_rectangle(bar_x, y, bar_x + bar_w, y + 18, outline="#555", fill="#2a2a2a")
            frac = min(used / max(total, 1), 1.0)
            color = "#4caf50" if frac < 0.6 else ("#ff9800" if frac < 0.85 else "#f44336")
            c.create_rectangle(bar_x, y, bar_x + int(bar_w * frac), y + 18, fill=color, outline="")
            c.create_text(bar_x + bar_w + 10, y + 9, anchor="w", fill="#eee",
                          text="%d/%d MiB  %d%%" % (used, total, util))

    def _update_cards(self, states, perm_ok):
        counts = {}
        for svc in self.cfg["services"]:
            kind = svc.get("kind", "sglang")
            c = counts.setdefault(kind, [0, 0])
            c[1] += 1
            if states.get(svc["id"], ("?", False))[0] == "running":
                c[0] += 1
            card = self.cards[svc["id"]]
            st, port_up = states.get(svc["id"], ("?", False))
            if st == "running":
                txt, color = "● 运行中", "#2e7d32"
            elif st == "exited":
                txt, color = "○ 已创建未运行", "#999"
            else:
                txt, color = "✕ 未创建", "#c62828"
            if port_up:
                txt += "（端口 %d 在线）" % svc["port"]
            card["status"].config(text=txt, foreground=color)
            model = svc.get("model_path") or "(未设置模型路径)"
            eng = {"sglang": "SGLang", "vllm": "vLLM", "gateway": "LiteLLM网关"}.get(svc.get("kind"), svc.get("kind", "?"))
            card["info"].config(text="[%s] 容器 %s | 端口 %d | %s" % (eng, svc["container"], svc["port"], model))
        for kind, fr in self.tab_frames.items():
            c = counts.get(kind, [0, 0])
            try:
                self.nb.tab(fr, text="%s (%d/%d)" % (self.tab_labels.get(kind, kind), c[0], c[1]))
            except Exception:
                pass

    # ---------- 服务操作 ----------
    def _check_gateway(self, svc):
        name = svc["container"]
        self.status("正在等待 LiteLLM 就绪…")
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            rc, out, err = self.docker.run(
                ["inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", name], timeout=10)
            if rc:
                self.status("无法查询网关状态 " + err.strip()[-200:])
                return
            if out.startswith(("exited ", "dead ")):
                alog("gateway " + out.strip())
                self.status("LiteLLM 已退出，退出码 " + out.split()[-1] + "，请查看日志")
                self.ui(lambda: self.open_logs(svc))
                return
            try:
                with client.open("http://127.0.0.1:%d/health/liveliness" % svc["port"],
                                 timeout=2) as response:
                    if response.status == 200 and out.startswith("running "):
                        self.status("LiteLLM 存活检查通过")
                        return
            except OSError:
                pass
            time.sleep(2)
        self.status("LiteLLM 90 秒内未通过存活检查，请查看日志")

    def start_service(self, svc):
        threading.Thread(target=self._start_worker, args=(svc,), daemon=True).start()

    def _start_worker(self, svc):
        alog("=== START clicked: %s (container=%s) ===" % (svc["id"], svc["container"]))
        try:
            conts = self.docker.containers()
            alog("containers-list ok: %s" % (list(conts.keys()) or "none"))
        except DockerPermError:
            alog("start BLOCKED: no docker permission")
            self.status("需要 Docker 权限，正在请求授权…")
            self.ui(self.ask_docker_pw)
            return
        except Exception as e:
            alog("start WORKER ERROR: %r" % e)
            self.status("启动出错: %s" % e)
            self.ui(lambda e=e: messagebox.showerror("启动出错", str(e)))
            return
        name = svc["container"]
        if name in conts and conts[name][0].startswith("Up"):
            alog("already running")
            self.status("%s 已在运行" % svc["name"])
            return
        if name in conts:
            alog("container exists but stopped -> docker start")
            self.status("正在启动 %s …" % name)
            rc, out, err = self.docker.run(["start", name], timeout=60)
            alog("docker start rc=%d" % rc)
            if not rc and svc["kind"] == "gateway":
                self._check_gateway(svc)
                return
            self.status("启动失败: %s" % err.strip() if rc else "%s 已启动" % name)
            return
        # 容器不存在 → 需要 docker run
        if svc["kind"] == "gateway":
            cfg_path = svc.get("config_path", "")
            if cfg_path and not os.path.exists(cfg_path):
                self.gen_gateway(silent=True)
                if not os.path.isfile(cfg_path):
                    return
        if svc["kind"] in ("sglang", "vllm") and not svc.get("model_path"):
            self.status("请先在「设置」里填写模型路径")
            return
        if port_open(svc["port"]):
            self.status("警告: 端口 %d 已被其他进程占用，启动可能失败" % svc["port"])
        if svc["kind"] == "sglang":
            cmd = build_sglang_command(svc)
        elif svc["kind"] == "vllm":
            cmd = build_vllm_command(svc)
        else:
            cmd = build_gateway_command(svc)
        alog("confirm-dialog: %s" % shlex.join(cmd)[:200])
        if not messagebox.askyesno("确认创建容器",
                                   "将执行：\n\n%s\n\n确认？" % shlex.join(cmd), parent=self):
            alog("user CANCELLED creation")
            self.status("已取消创建 %s" % name)
            return
        alog("user CONFIRMED creation -> docker run")
        self.status("正在创建并启动 %s（拉镜像/加载权重可能需要几分钟）…" % name)
        rc, out, err = self.docker.run(cmd[1:], timeout=900)
        alog("docker run rc=%d err=%s" % (rc, err.strip()[-300:]))
        if rc == 0 and svc["kind"] == "gateway":
            self._check_gateway(svc)
        elif rc == 0:
            self.status("%s 创建成功，正在加载模型…" % name)
        else:
            self.status("创建失败: %s" % (err.strip()[-400:] or out.strip()[-400:]))
        self._poll_once()

    def stop_service(self, svc):
        def work():
            name = svc["container"]
            try:
                rc, out, err = self.docker.run(["stop", name], timeout=120)
                self.status(("已停止 " if rc == 0 else "停止失败: ") + name + ("" if rc == 0 else err.strip()[-200:]))
            except DockerPermError:
                self.status("需要 Docker 权限，正在请求授权…")
                self.ui(self.ask_docker_pw)
            except Exception as e:
                alog("stop WORKER ERROR: %r" % e)
                self.status("操作出错: %s" % e)
            self._poll_once()
        threading.Thread(target=work, daemon=True).start()

    def restart_service(self, svc):
        def work():
            name = svc["container"]
            try:
                rc, out, err = self.docker.run(["restart", name], timeout=180)
                if not rc and svc["kind"] == "gateway":
                    self._check_gateway(svc)
                else:
                    self.status(("已重启 " if rc == 0 else "重启失败: ") + name)
            except DockerPermError:
                self.status("需要 Docker 权限，正在请求授权…")
                self.ui(self.ask_docker_pw)
            except Exception as e:
                alog("restart WORKER ERROR: %r" % e)
                self.status("操作出错: %s" % e)
            self._poll_once()
        threading.Thread(target=work, daemon=True).start()

    def remove_service(self, svc):
        if not messagebox.askyesno("删除容器",
                                   "将执行 docker rm -f %s\n容器会被彻底删除（权重缓存不受影响）。确认？" % svc["container"],
                                   parent=self):
            return
        def work():
            try:
                rc, out, err = self.docker.run(["rm", "-f", svc["container"]], timeout=120)
                self.status(("已删除容器 " if rc == 0 else "删除失败: ") + svc["container"])
            except DockerPermError:
                self.status("需要 Docker 权限，正在请求授权…")
                self.ui(self.ask_docker_pw)
            except Exception as e:
                alog("remove WORKER ERROR: %r" % e)
                self.status("操作出错: %s" % e)
            self._poll_once()
        threading.Thread(target=work, daemon=True).start()

    def start_all(self):
        order = [s for s in self.cfg["services"] if s.get("kind") in ("sglang", "vllm")] + \
                [s for s in self.cfg["services"] if s.get("kind") == "gateway"]
        for s in order:
            self.start_service(s)

    def stop_all(self):
        for s in self.cfg["services"]:
            self.stop_service(s)

    # ---------- 命令预览 / 设置 ----------
    def preview_cmd(self, svc):
        if svc["kind"] == "sglang":
            cmd = build_sglang_command(svc)
        elif svc["kind"] == "vllm":
            cmd = build_vllm_command(svc)
        else:
            cmd = build_gateway_command(svc)
        top = tk.Toplevel(self)
        top.title("命令预览 — %s" % svc["name"])
        top.geometry("760x300")
        t = tk.Text(top, wrap="word")
        t.pack(fill="both", expand=True)
        t.insert("1.0", shlex.join(cmd))
        ttk.Button(top, text="关闭", command=top.destroy).pack(pady=4)

    def edit_service(self, svc):
        top = tk.Toplevel(self)
        top.title("设置 — %s" % svc["name"])
        top.geometry("560x480")
        top.transient(self)
        kind = svc.get("kind")
        common = [("显示名称", "name"), ("容器名", "container"), ("镜像", "image"),
                  ("端口", "port"), ("模型路径 (HF repo id)", "model_path"),
                  ("对外模型名", "served_model_name"),
                  ("显存比例/利用率(vllm=gpu-memory-utilization)" if kind == "vllm" else "显存比例 mem-fraction-static", "mem_fraction"),
                  (f"模型缓存目录(宿主路径, 默认 {STORAGE_ROOT}/SGLang)", "cache_dir")]
        if kind == "gateway":
            fields = common[:4] + [("网关配置文件路径", "config_path")]
        elif kind == "vllm":
            fields = common + [("环境变量(空格分隔, 如 HF_HUB_DISABLE_XET=1 VLLM_USE_DEEP_GEMM=0)", "env"),
                               ("入口命令(留空=用镜像默认)", "entrypoint"),
                               ("shm-size(默认 16g)", "shm"),
                               ("GPU 设备(留空=全部, 如 0 或 0,1)", "gpus"),
                               ("附加参数(如 --quantization modelopt_fp4 --max-num-seqs 32)", "extra_args")]
        else:
            fields = common + [("TP", "tp"),
                               ("KV Cache 精度(留空=不加该参数)", "kv_cache_dtype"),
                               ("环境变量(空格分隔, 如 HF_HUB_DISABLE_XET=1)", "env"),
                               ("入口命令(默认 sglang serve)", "entrypoint"),
                               ("shm-size(默认 16g)", "shm"),
                               ("GPU 设备(留空=全部, 如 0 或 0,1)", "gpus"),
                               ("附加参数", "extra_args")]
        entries = {}
        form = ttk.Frame(top, padding=10)
        form.pack(fill="both", expand=True)
        for i, (label, key) in enumerate(fields):
            ttk.Label(form, text=label).grid(row=i, column=0, sticky="w", pady=3)
            var = tk.StringVar(value=str(svc.get(key, "")))
            ttk.Entry(form, textvariable=var, width=52).grid(row=i, column=1, sticky="we", pady=3)
            entries[key] = var
        form.columnconfigure(1, weight=1)

        def save():
            for _, key in fields:
                v = entries[key].get().strip()
                if key == "port":
                    svc[key] = int(v) if v.isdigit() else svc.get(key)
                else:
                    svc[key] = v
            save_config(self.cfg)
            self._poll_once()
            top.destroy()
            self.status("已保存 %s 的设置（如容器已在运行，需重建容器才会生效）" % svc["name"])
        ttk.Button(top, text="保存", command=save).pack(pady=6)

    # ---------- 网关配置 ----------
    def add_service(self, kind):
        top = tk.Toplevel(self)
        top.title("添加 %s 模型卡片" % self.tab_labels.get(kind, kind))
        top.geometry("640x620")
        top.transient(self)
        used_ports = [s.get("port") for s in self.cfg["services"] if isinstance(s.get("port"), int)]
        suggest_port = max(used_ports) + 1 if used_ports else 30003
        stamp = int(time.time()) % 100000
        defaults = {
            "sglang": {"image": "lmsysorg/sglang:latest", "entrypoint": "sglang serve",
                       "mem_fraction": "0.5", "extra_args": "--trust-remote-code"},
            "vllm": {"image": "vllm/vllm-openai:latest", "entrypoint": "",
                     "mem_fraction": "0.4", "extra_args": "--trust-remote-code"},
        }[kind]
        svc0 = {"kind": kind, "container": "%s-m%d" % (kind, stamp), "port": suggest_port,
                "shm": "16g", "env": "HF_HUB_DISABLE_XET=1",
                "cache_dir": str(STORAGE_ROOT / "vLLM") if kind == "vllm" else str(STORAGE_ROOT / "SGLang"), **defaults}
        fields = [("显示名称", "name"), ("容器名", "container"), ("镜像", "image"),
                  ("端口", "port"), ("模型路径 (HF repo id)", "model_path"),
                  ("对外模型名", "served_model_name"),
                  ("显存比例/利用率" + ("(vllm=gpu-memory-utilization)" if kind == "vllm" else "(mem-fraction-static)"), "mem_fraction"),
                  ("环境变量(空格分隔)", "env"),
                  ("入口命令(留空=用镜像默认, 如 vllm serve)", "entrypoint"),
                  ("shm-size", "shm"),
                  ("模型缓存目录(宿主路径)", "cache_dir"),
                  ("附加参数", "extra_args")]
        entries = {}
        form = ttk.Frame(top, padding=10)
        form.pack(fill="both", expand=True)
        for i, (label, key) in enumerate(fields):
            ttk.Label(form, text=label).grid(row=i, column=0, sticky="w", pady=3)
            var = tk.StringVar(value=str(svc0.get(key, "")))
            ttk.Entry(form, textvariable=var, width=56).grid(row=i, column=1, sticky="we", pady=3)
            entries[key] = var
        form.columnconfigure(1, weight=1)

        def save():
            svc = {"id": "svc-%d" % stamp, "kind": kind}
            for _, key in fields:
                v = entries[key].get().strip()
                svc[key] = int(v) if key == "port" and v.isdigit() else v
            if not svc.get("model_path") or not svc.get("served_model_name"):
                messagebox.showerror("信息不全", "模型路径和对外模型名都要填", parent=top)
                return
            self.cfg["services"].append(svc)
            save_config(self.cfg)
            self.cards[svc["id"]] = self._make_card(self.tab_frames[kind], svc)
            top.destroy()
            self._poll_once()
            alog("add_service: %s kind=%s" % (svc.get("name"), kind))
            self.status("已添加「%s」卡片——点它的「启动」即创建容器" % svc.get("name"))
        ttk.Button(top, text="保存并添加卡片", command=save).pack(pady=6)

    def open_planner(self):
        PlannerWindow(self, self)

    def gen_gateway(self, silent=False):
        svc = next((s for s in self.cfg["services"] if s["kind"] == "gateway"), None)
        if not svc:
            return
        path = svc.get("config_path") or str(STORAGE_ROOT / "SGLang/litellm_config.yaml")
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            yaml = gen_gateway_yaml(self.cfg)
            fd = os.open(path, os.O_CREAT | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                # 当前 LiteLLM 镜像以非 root UID 65532 读取绑定挂载的配置。
                os.fchmod(fd, 0o600)
                subprocess.run(["setfacl", "-m", "u:65532:r,g::---,o::---", path], check=True)
                f.write(yaml)
                f.truncate()
            if not silent:
                self.status("已生成网关配置: %s" % path)
        except Exception as e:
            if not silent:
                messagebox.showerror("生成失败", str(e))
            self.status("网关配置生成失败: %s" % e)

    # ---------- 日志 ----------
    def open_logs(self, svc):
        name = svc["container"]
        top = tk.Toplevel(self)
        top.title("日志 — %s" % name)
        top.geometry("860x480")
        t = tk.Text(top, wrap="char", bg="#111", fg="#ddd", font=("Mono", 9))
        sb = ttk.Scrollbar(top, command=t.yview)
        t.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        t.pack(fill="both", expand=True)
        state = {"proc": None, "on": True}

        guard = threading.Lock()

        def kill():
            self._log_windows.discard(kill)
            with guard:
                state["on"] = False
                p = state["proc"]
            try:
                if p and p.poll() is None:
                    p.terminate()
            except OSError as exc:
                alog("log shutdown: %s" % exc)
            finally:
                top.destroy()

        self._log_windows.add(kill)

        def work():
            cmd = (["sudo", "-S", "-p", ""] if self.docker._use_sudo else []) + \
                  ["docker", "logs", "-f", "--tail", "200", name]
            try:
                with guard:
                    if not state["on"]:
                        return
                    p = subprocess.Popen(cmd, stdin=subprocess.PIPE if self.docker._use_sudo else None,
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                    state["proc"] = p
                if self.docker._use_sudo:
                    try:
                        p.stdin.write((self.docker._pw + "\n").encode())
                        p.stdin.flush()
                        p.stdin.close()
                    except Exception:
                        pass
                for raw in iter(p.stdout.readline, b""):
                    if not state["on"]:
                        break
                    line = raw.decode(errors="replace")
                    self.ui(lambda line=line: state["on"] and (t.insert("end", line), t.see("end")))
            except Exception as e:
                self.ui(lambda e=e: state["on"] and t.insert("end", "日志读取失败: %s\n" % e))
            finally:
                if state["proc"] is not None:
                    state["proc"].stdout.close()
                    state["proc"].wait()

        ttk.Button(top, text="停止跟随并关闭", command=kill).pack(side="bottom", pady=4)
        threading.Thread(target=work, daemon=True).start()
        top.protocol("WM_DELETE_WINDOW", kill)

    # ---------- 聊天测试 ----------
    def open_chat(self):
        top = tk.Toplevel(self)
        top.title("聊天测试 (OpenAI 兼容)")
        top.geometry("760x560")
        bar = ttk.Frame(top)
        bar.pack(fill="x", padx=8, pady=4)
        model_var = tk.StringVar()
        cb = ttk.Combobox(bar, textvariable=model_var, width=30)
        cb.pack(side="left")
        status_var = tk.StringVar(value="就绪")

        def refresh_models():
            def work():
                try:
                    req = urllib.request.Request("http://127.0.0.1:11434/v1/models")
                    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as r:
                        data = json.load(r)
                    ids = [m["id"] for m in data.get("data", [])]
                    self.ui(lambda: (cb.config(values=ids),
                                     model_var.set(ids[0] if ids and not model_var.get() else model_var.get()),
                                     status_var.set("已加载 %d 个模型" % len(ids))))
                except Exception as e:
                    self.ui(lambda e=e: status_var.set("模型列表获取失败: %s" % e))
            threading.Thread(target=work, daemon=True).start()
        ttk.Button(bar, text="刷新模型列表", command=refresh_models).pack(side="left", padx=4)
        ttk.Label(bar, textvariable=status_var, foreground="#666").pack(side="left", padx=8)
        refresh_models()

        out = tk.Text(top, wrap="word", bg="#111", fg="#ddd", font=("Mono", 10))
        out.tag_configure("think", foreground="#8a93a5")
        out.pack(fill="both", expand=True, padx=8)
        inp = tk.Text(top, height=3, wrap="word")
        inp.pack(fill="x", padx=8, pady=(4, 0))

        state = {"busy": False}

        def text_of(part):
            if isinstance(part, str):
                return part
            if isinstance(part, list):
                return "".join(p.get("text", "") for p in part if isinstance(p, dict))
            return ""

        send_btn = ttk.Button(top, text="发送 (Ctrl+Enter)", command=lambda: send())
        send_btn.pack(pady=4)

        def send():
            if state["busy"]:
                return
            prompt = inp.get("1.0", "end").strip()
            model = model_var.get().strip()
            if not model:
                out.insert("end", "\n[提示] 顶部还没选模型——点「刷新模型列表」后再选一个\n")
                out.see("end")
                return
            if not prompt:
                out.insert("end", "\n[提示] 请输入内容\n")
                out.see("end")
                return
            state["busy"] = True
            send_btn.config(state="disabled")
            status_var.set("请求 %s 中…" % model)
            inp.delete("1.0", "end")
            out.insert("end", "\n>>> [%s] %s\n" % (model, prompt))
            out.see("end")

            def work():
                payload = json.dumps({"model": model,
                                      "messages": [{"role": "user", "content": prompt}],
                                      "stream": True, "max_tokens": 2048}).encode()
                req = urllib.request.Request("http://127.0.0.1:11434/v1/chat/completions",
                                             data=payload,
                                             headers={"Content-Type": "application/json"})
                buf_r, buf_c = [], []
                mark = {"idx": None}
                sep = {"done": False}

                def redraw():
                    idx = mark["idx"]
                    if idx is None:
                        mark["idx"] = out.index("end-1c")
                    else:
                        out.delete(idx, "end")
                    r, c = "".join(buf_r), "".join(buf_c)
                    if r:
                        out.insert("end", r, "think")
                    if r and c and not sep["done"]:
                        out.insert("end", "\n── 回复 ──\n")
                        sep["done"] = True
                    if c:
                        out.insert("end", c)
                    out.see("end")

                def tick():
                    status_var.set("流式接收中… 思考 %d 字 / 回复 %d 字"
                                   % (sum(map(len, buf_r)), sum(map(len, buf_c))))

                try:
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                    with opener.open(req, timeout=600) as r:
                        for raw in r:
                            line = raw.decode(errors="replace").strip()
                            if not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                delta = json.loads(data_str)["choices"][0].get("delta", {})
                            except Exception:
                                continue
                            rt, ct = text_of(delta.get("reasoning_content")), text_of(delta.get("content"))
                            if rt:
                                buf_r.append(rt)
                            if ct:
                                buf_c.append(ct)
                            if rt or ct:
                                self.ui(redraw)
                                self.ui(tick)
                except Exception as e:
                    self.ui(lambda e=e: out.insert("end", "\n[错误] %s\n" % e))
                finally:
                    self.ui(lambda: out.insert("end", "\n"))
                    self.ui(lambda: (status_var.set("完成"), send_btn.config(state="normal")))
                    state["busy"] = False

            threading.Thread(target=work, daemon=True).start()

        top.bind("<Control-Key-Return>", lambda e: send())
        inp.bind("<Control-Key-Return>", lambda e: send())

    def open_cfg_dir(self):
        try:
            subprocess.Popen(["xdg-open", CONFIG_DIR])
        except Exception:
            self.status("配置文件在: %s" % CONFIG_PATH)

    # ---------- 退出 ----------
    def _on_close(self):
        if self._stop.is_set():
            return
        self._stop.set()
        try:
            for close in list(self._log_windows):
                try:
                    close()
                except Exception as exc:
                    alog("log window close failed: %s" % exc)
        finally:
            self.destroy()


if __name__ == "__main__":
    app = App()
    app.mainloop()
