import React, { useEffect, useState, useRef } from "react";
import { createRoot } from "react-dom/client";
import {
  Sliders,
  Columns2,
  Search,
  Library,
  Download,
  Layers,
  Server,
  MessagesSquare,
  Network,
  Activity,
  ChartNoAxesCombined,
  Cpu,
  Plus,
  Play,
  Square,
  RotateCw,
  Settings2,
  Terminal,
  FileText,
  RefreshCw,
  Trash2,
  X,
  ArrowUp,
  Copy,
  Box,
  ChevronRight,
  SlidersHorizontal,
} from "lucide-react";
import Markdown from "react-markdown";
import gfm from "remark-gfm";
import "./style.css";
import Performance, { HomeLoad, Reading } from "./Performance";
import { readChat } from "./stream";
import { Schedule, Compare } from "./Models";
import Catalog from "./Catalog";

type Row = Record<string, any>;
type Service = Row & { id: string; name: string; port: number; kind: string };
type Thread = {
  id: string;
  model: string;
  service: string;
  messages: {
    role: string;
    content: string;
    reason?: string;
    metrics?: Row;
    model?: string;
  }[];
};
const nav = [
  "推理服务",
  "聊天工作台",
  "API 网关",
  "GPU 监控",
  "容量规划",
  "发现模型",
  "下载中心",
  "本地模型",
  "推理性能",
  "自动调度",
  "模型对比",
];
const icons = [
  Server,
  MessagesSquare,
  Network,
  Activity,
  ChartNoAxesCombined,
  Search,
  Download,
  Library,
  Activity,
  Sliders,
  Columns2,
];
const labels: Row = { sglang: "SGLang", vllm: "vLLM", gateway: "LiteLLM" };
const fields: Row = {
  id: "服务 ID",
  name: "显示名称",
  container: "容器名",
  port: "端口",
  image: "Docker 镜像",
  model_path: "模型路径 / Hugging Face ID",
  served_model_name: "模型别名",
  mem_fraction: "显存比例",
  gpus: "GPU 编号（空为全部）",
  shm: "共享内存",
  cache_dir: "权重缓存目录",
  tp: "张量并行",
  kv_cache_dtype: "KV 缓存类型",
  env: "环境变量",
  entrypoint: "启动入口",
  extra_args: "额外参数",
};
const headers = { "X-Ctl": "1", "Content-Type": "application/json" };
async function api(path: string, data?: unknown) {
  const res = await fetch("/api/" + path, {
    headers,
    ...(data ? { method: "POST", body: JSON.stringify(data) } : {}),
  });
  if (!res.ok)
    throw Error((await res.json().catch(() => null))?.detail || res.statusText);
  return res.json();
}
const act = (s: Service, a: string) =>
  api("action/" + encodeURIComponent(s.id) + "/" + a, {});
function Editor({
  s,
  seed,
  canStart,
  close,
  done,
}: {
  s?: Service;
  seed?: Row;
  canStart: boolean;
  close: () => void;
  done: () => void;
}) {
  const [v, set] = useState<Row>(
    s ||
      seed || {
        kind: "sglang",
        image: "lmsysorg/sglang:latest",
        port: 30003,
        tp: "1",
        mem_fraction: "0.5",
        shm: "16g",
      },
  );
  const gateway = v.kind === "gateway";
  return (
    <form
      onSubmit={async (e) => {
        e.preventDefault();
        const { state, online, profile, ...service } = v;
        await api("service", { original: s?.id, service });
        done();
        if (
          (e.nativeEvent as SubmitEvent).submitter?.getAttribute("value") ===
          "start"
        ) {
          await act(service as Service, "start");
        }
      }}
    >
      <h2>{s ? "服务设置" : "添加服务"}</h2>
      {!s && (
        <select
          value={v.kind}
          onChange={(e) =>
            set({
              ...v,
              kind: e.target.value,
              image:
                e.target.value === "sglang"
                  ? "lmsysorg/sglang:latest"
                  : "vllm/vllm-openai:latest",
            })
          }
        >
          <option value="sglang">SGLang</option>
          <option value="vllm">vLLM</option>
        </select>
      )}
      <div className="grid">
        {Object.keys(fields)
          .filter((k) =>
            gateway
              ? ["id", "name", "container", "port", "image"].includes(k)
              : v.kind === "sglang" || !["tp", "kv_cache_dtype"].includes(k),
          )
          .map((k) => (
            <label key={k}>
              {fields[k]}
              <input
                disabled={!!s && k === "id"}
                required={[
                  "name",
                  "container",
                  "id",
                  "image",
                  "port",
                  "served_model_name",
                ].includes(k)}
                type={k === "port" ? "number" : "text"}
                value={v[k] ?? ""}
                onChange={(e) =>
                  set({
                    ...v,
                    [k]: k === "port" ? Number(e.target.value) : e.target.value,
                  })
                }
              />
            </label>
          ))}
      </div>
      <p>仅保存 Web 副本，已有容器需重建后生效。</p>
      <div className="row">
        {s && !gateway && (
          <button
            type="button"
            onClick={async () => {
              if (confirm("仅移除 Web 卡片，容器将保留。确定移除？")) {
                await api("service", {
                  service: {},
                  original: s.id,
                  delete: true,
                });
                done();
              }
            }}
          >
            <Trash2 />
            移除
          </button>
        )}
        <span />
        <button type="button" onClick={close}>
          取消
        </button>
        <button>保存配置</button>
        {seed && (
          <button className="primary" disabled={!canStart} value="start">
            保存并启动
          </button>
        )}
      </div>
    </form>
  );
}
function Planner({
  services,
  cards,
  done,
}: {
  services: Service[];
  cards: Row;
  done: () => void;
}) {
  const [opts, set] = useState<Row>({
    gpu: Object.keys(cards)[0],
    head: 8,
    balanced: true,
    concs: Object.fromEntries(
      services.filter((s) => s.profile).map((s) => [s.id, 8]),
    ),
    protect: [],
  });
  const [plan, result] = useState<Row>();
  function change(p: Row) {
    set({ ...opts, ...p });
    result(undefined);
  }
  return (
    <>
      <article>
        <h2>单卡显存分配</h2>
        <p>
          按档案估算，未扣除其他进程占用。上下文表示单模型的共享缓存预算，不保证每个并发请求都能用满。
        </p>
        <label>
          分配策略
          <select
            value={opts.balanced ? "balanced" : "order"}
            onChange={(e) =>
              change({ balanced: e.target.value === "balanced" })
            }
          >
            <option value="balanced">均衡分配 · 最大化共同上下文</option>
            <option value="order">顺序优先 · 沿用原规划器</option>
          </select>
        </label>
        <div className="grid">
          <label>
            目标显卡
            <select onChange={(e) => change({ gpu: e.target.value })}>
              {Object.entries(cards).map(([k, v]) => (
                <option key={k} value={k}>
                  {v[0]}
                </option>
              ))}
            </select>
          </label>
          <label>
            预留显存 · GiB
            <input
              type="number"
              min="0"
              value={opts.head}
              onChange={(e) => change({ head: +e.target.value })}
            />
          </label>
        </div>
        {services
          .filter((s) => s.kind !== "gateway")
          .map((s) => (
            <div className="row line" key={s.id}>
              <b>{s.name}</b>
              <span />
              {s.profile ? (
                <>
                  <small>并发（0 排除）</small>
                  <input
                    style={{ width: 75 }}
                    type="number"
                    min="0"
                    value={opts.concs[s.id] || 0}
                    onChange={(e) => {
                      let concs = { ...opts.concs };
                      if (+e.target.value) concs[s.id] = +e.target.value;
                      else delete concs[s.id];
                      change({ concs });
                    }}
                  />
                  <label>
                    <input
                      type="checkbox"
                      onChange={(e) =>
                        change({
                          protect: e.target.checked
                            ? [...opts.protect, s.id]
                            : opts.protect.filter((k: string) => k !== s.id),
                        })
                      }
                    />
                    保留原生上下文
                  </label>
                </>
              ) : (
                "缺少匹配档案"
              )}
            </div>
          ))}
        <button
          className="primary"
          onClick={async () => result(await api("plan", opts))}
        >
          计算方案
        </button>
      </article>
      {plan && (
        <article>
          <h2>
            {plan.feasible ? "可行" : "预算不足"} · {plan.used_gib.toFixed(1)} /{" "}
            {plan.avail_gib.toFixed(1)} GiB
          </h2>
          {plan.notes.map((n: string) => (
            <p key={n}>{n}</p>
          ))}
          {plan.rows.map((r: Row) => (
            <div className="line" key={r.model}>
              {r.model} · {r.verified ? "实测档案" : "估算档案"} ·{" "}
              {r.total_gib.toFixed(1)} GiB · 显存比例 {r.fraction}
              <p>
                {r.ctx.toLocaleString()} tokens · 并发 {r.conc}
              </p>
              <div className="breakdown">
                {[r.weights, r.kv_gib, r.state_gib, r.overhead].map((n, i) => (
                  <div
                    key={i}
                    style={{
                      flex: n,
                      background: ["#a593ff", "#52d5b9", "#e1b474", "#7885ac"][
                        i
                      ],
                    }}
                  />
                ))}
              </div>
              <small>
                权重 {r.weights.toFixed(2)}　KV 缓存 {r.kv_gib.toFixed(2)}
                　并发状态 {r.state_gib.toFixed(2)}　运行开销{" "}
                {r.overhead.toFixed(2)} GiB
              </small>
              <pre>{r.flags}</pre>
            </div>
          ))}
          {plan.frontier && (
            <details>
              <summary>上下文权衡（第二个模型 / 第一个模型）</summary>
              {plan.frontier.map((r: string[]) => (
                <pre key={r[0]}>{r.join("   ")}</pre>
              ))}
            </details>
          )}
          <button
            disabled={!plan.feasible}
            onClick={async () => {
              if (confirm("写入 Web 配置？重建容器后生效。")) {
                await api("plan", { ...opts, apply: true });
                done();
              }
            }}
          >
            应用方案
          </button>
        </article>
      )}
    </>
  );
}

function Chat({ services }: { services: Service[] }) {
  const [threads, list] = useState<Thread[]>([]),
    [id, select] = useState(""),
    [draft, type] = useState(""),
    [busy, working] = useState(false);
  const [sid, route] = useState(
    services.find((s) => s.kind === "gateway" && s.online)?.id ||
      services.find((s) => s.online)?.id ||
      services[0]?.id ||
      "",
  );
  const [model, pick] = useState(""),
    [models, choices] = useState<string[]>([]),
    [params, set] = useState<Row>({
      temperature: 0.7,
      top_p: 1,
      max_tokens: 2048,
    }),
    [system, prompt] = useState(""),
    [show, toggle] = useState(false);
  const abort = useRef<AbortController | null>(null),
    end = useRef<HTMLDivElement>(null);
  const current = threads.find((t) => t.id === id);
  useEffect(() => {
    api("chats").then(list);
  }, []);
  useEffect(() => {
    end.current?.scrollIntoView();
  }, [threads, id]);
  useEffect(() => {
    let active = true;
    const svc = services.find((s) => s.id === sid);
    const fallback = (svc?.kind === "gateway" ? services : [svc]).flatMap(
      (s) => (s?.served_model_name ? [s.served_model_name] : []),
    );
    function use(ids: string[]) {
      if (active) {
        choices(ids);
        pick((m) => m || ids[0] || "");
      }
    }
    if (sid)
      api("models/" + sid)
        .then((ids) => use(ids.length ? ids : fallback))
        .catch(() => use(fallback));
    return () => {
      active = false;
    };
  }, [sid, services.map((s) => s.online).join()]);
  async function send() {
    if (!draft.trim() || busy || !model) return;
    const messages = [
      ...(current?.messages || []),
      { role: "user", content: draft },
    ];
    const tid = id || crypto.randomUUID();
    let metrics: Row | undefined;
    let content = "",
      reason = "";
    const update = () => {
      let chat = {
        id: tid,
        service: sid,
        model,
        messages: [
          ...messages,
          { role: "assistant", content, reason, metrics, model },
        ],
      };
      list((old) => [chat, ...old.filter((t) => t.id !== tid)]);
      return chat;
    };
    select(tid);
    type("");
    working(true);
    update();
    const controller = new AbortController();
    abort.current = controller;
    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers,
        signal: controller.signal,
        body: JSON.stringify({
          ...params,
          model,
          service: sid,
          messages: [
            ...(system ? [{ role: "system", content: system }] : []),
            ...messages.map(({ role, content }) => ({ role, content })),
          ],
        }),
      });
      await readChat(res, (data) => {
        if (data.ctl) metrics = data.ctl;
        const d = data.choices?.[0]?.delta;
        if (d) {
          content += d.content || "";
          reason += d.reasoning_content || d.reasoning || "";
        }
        update();
      });
      if (!content && !reason) throw Error("模型返回空内容");
    } catch (e) {
      if (!controller.signal.aborted) {
        type(messages.at(-1)!.content);
        alert(String(e));
      }
    } finally {
      working(false);
      if (content || reason) await api("chats", update());
      else {
        list((old) => [
          ...(current ? [current] : []),
          ...old.filter((t) => t.id !== tid),
        ]);
        select(id);
      }
    }
  }
  return (
    <div className="chat">
      <aside>
        <button disabled={busy} onClick={() => select("")}>
          <Plus />
          新对话
        </button>
        {threads.map((t) => (
          <div className="row" key={t.id}>
            <button
              disabled={busy}
              className={id === t.id ? "active" : ""}
              onClick={() => {
                select(t.id);
                route(t.service);
                pick(t.model);
              }}
            >
              <span>{t.messages[0].content}</span>
            </button>
            <button
              disabled={busy}
              title="删除会话"
              onClick={async () => {
                if (confirm("删除这段对话？")) {
                  await api("chats", { id: t.id, delete: true });
                  list(threads.filter((x) => x !== t));
                  if (id === t.id) select("");
                }
              }}
            >
              <Trash2 />
            </button>
          </div>
        ))}
      </aside>
      <div className="talk">
        <div className="row">
          <select
            disabled={busy}
            value={sid}
            onChange={(e) => {
              route(e.target.value);
              pick("");
            }}
          >
            {services.map((s) => (
              <option value={s.id} key={s.id}>
                {s.name}
              </option>
            ))}
          </select>
          <input
            disabled={busy}
            placeholder="模型别名"
            list="models"
            value={model}
            onChange={(e) => pick(e.target.value)}
          />
          <datalist id="models">
            {models.map((m) => (
              <option key={m}>{m}</option>
            ))}
          </datalist>
          <button title="推理参数" onClick={() => toggle(!show)}>
            <SlidersHorizontal />
          </button>
        </div>
        {show && (
          <article>
            <textarea
              placeholder="系统提示词（当前工作台）"
              value={system}
              onChange={(e) => prompt(e.target.value)}
            />
            <div className="row">
              {Object.keys(params).map((k) => (
                <label key={k}>
                  {k}
                  <input
                    type="number"
                    step="any"
                    value={params[k]}
                    onChange={(e) => set({ ...params, [k]: +e.target.value })}
                  />
                </label>
              ))}
            </div>
          </article>
        )}
        <div className="transcript">
          {!current && (
            <center>
              <MessagesSquare size={40} />
              <h2>开始一段新对话</h2>
              <p>选择服务和模型，在下方输入问题</p>
            </center>
          )}
          {current?.messages.map((m, i) => (
            <section key={i}>
              <b>{m.role === "user" ? "你" : m.model || current.model}</b>
              {m.reason && (
                <details>
                  <summary>思考过程</summary>
                  {m.reason}
                </details>
              )}
              <Markdown
                remarkPlugins={[gfm]}
                skipHtml
                components={{ img: () => null }}
              >
                {m.content || "…"}
              </Markdown>
              {m.metrics && <Reading r={m.metrics} />}
            </section>
          ))}
          <div ref={end} />
        </div>
        <div className="row compose">
          <textarea
            rows={3}
            placeholder="输入消息，Enter 发送，Shift + Enter 换行"
            value={draft}
            onChange={(e) => type(e.target.value)}
            onKeyDown={(e) => {
              if (e.key !== "Enter" || e.shiftKey || e.altKey) return;
              // WebKit can report keyCode 229 when confirming an IME candidate.
              if (e.nativeEvent.isComposing || e.nativeEvent.keyCode === 229)
                return;
              e.preventDefault();
              if (!e.repeat) void send();
            }}
          />
          <button
            className="primary"
            title={busy ? "停止" : "发送"}
            disabled={!busy && (!model || !draft.trim())}
            onClick={() => (busy ? abort.current?.abort() : send())}
          >
            {busy ? <Square /> : <ArrowUp />}
          </button>
        </div>
      </div>
    </div>
  );
}
function App() {
  const [page, go] = useState(0),
    [data, set] = useState<Row>({ services: [], gpu: [] }),
    [samples, track] = useState<Row[]>([]),
    [dialog, open] = useState<Row>(),
    [message, notify] = useState(""),
    [pending, wait] = useState("");
  const services: Service[] = data.services;
  const fetching = useRef(false);
  async function refresh() {
    if (fetching.current) return;
    fetching.current = true;
    const d = await api("status").finally(() => {
      fetching.current = false;
    });
    set(d);
    track((old) => [
      ...old.slice(-59),
      Object.fromEntries(
        d.gpu.map(([id, , u, t, a]: any[]) => [id, [(100 * u) / t, a]]),
      ),
    ]);
  }
  useEffect(() => {
    refresh().catch((e) => notify(String(e)));
    const interval = setInterval(refresh, 4000);
    function error(e: PromiseRejectionEvent) {
      notify(String(e.reason));
    }
    window.addEventListener("unhandledrejection", error);
    return () => {
      clearInterval(interval);
      window.removeEventListener("unhandledrejection", error);
    };
  }, []);
  useEffect(() => {
    if (!message) return;
    const timer = setTimeout(() => notify(""), 6000);
    return () => clearTimeout(timer);
  }, [message]);
  useEffect(() => {
    if (dialog?.action !== "logs") return;
    const timer = setInterval(async () => {
      let text = await act(dialog.s, "logs");
      open((d) =>
        d?.s === dialog.s && d?.action === "logs" ? { ...d, text } : d,
      );
    }, 3000);
    return () => clearInterval(timer);
  }, [dialog?.s, dialog?.action]);
  function done() {
    open(undefined);
    notify("Web 配置已更新");
    refresh();
  }
  async function execute(s: Service, a: string) {
    const warn: Row = {
      stop: "停止容器会中断当前请求",
      restart: "按原容器参数重启会中断当前请求",
      rebuild:
        "将强制删除同名容器及其可写层，并按 Web 配置重建。原桌面版也会受影响，失败时需手动恢复",
      yaml: "覆盖 Web 网关 YAML，清除副本中的自定义设置。默认网关监听所有网卡且无密钥",
    };
    if (s.kind === "gateway" && a === "start")
      warn.start = "默认网关可能向局域网开放无密钥 API";
    if (warn[a] && !confirm(s.container + " · " + warn[a] + "。继续？")) return;
    wait(s.id);
    try {
      const text = await act(s, a);
      if (["logs", "command", "yaml"].includes(a)) open({ s, action: a, text });
      else {
        notify(s.name + " · 操作完成");
        refresh();
      }
    } finally {
      wait("");
    }
  }
  async function batch(action: "start" | "stop") {
    const starting = action === "start";
    const targets = services
      .filter((s) => (starting ? s.state !== "running" : s.state === "running"))
      .sort(
        (a, b) =>
          (Number(a.kind === "gateway") - Number(b.kind === "gateway")) *
          (starting ? 1 : -1),
      );
    if (!targets.length) return notify("无需操作");
    const warning = starting
      ? "启动所列服务，默认网关可能向局域网开放无密钥 API"
      : "停止所列服务并中断当前请求";
    if (!confirm(warning + "？\n" + targets.map((s) => s.container).join("\n")))
      return;
    const errors: string[] = [];
    try {
      for (const s of targets) {
        wait(s.id);
        try {
          await act(s, action);
        } catch (e) {
          errors.push(s.name + " " + String(e));
        }
      }
      notify(errors.join(" · ") || "批量操作完成");
    } finally {
      wait("");
      refresh();
    }
  }
  const visible = services.filter(
    (s) => (s.kind === "gateway") === (page === 2),
  );
  return (
    <div className="shell">
      <nav>
        <h2>
          <i>
            <Layers />
          </i>
          llm-ctl <small>Studio</small>
        </h2>
        <small className="cap">工作空间</small>
        {icons.map((Icon, i) => (
          <button
            key={i}
            title={nav[i]}
            className={page === i ? "active" : ""}
            onClick={() => go(i)}
          >
            <Icon />
            {nav[i]}
            {page === i && <ChevronRight />}
          </button>
        ))}
        <footer>
          <small>本地工作站</small>
          <div>
            <em className={data.cards ? "on" : ""} />
            127.0.0.1
          </div>
          <small>Web v1.3</small>
        </footer>
      </nav>
      <main>
        <header className="row">
          <h1>{nav[page]}</h1>
          <span />
          <button title="刷新" onClick={refresh}>
            <RefreshCw />
          </button>
          {page === 0 && (
            <button className="primary" onClick={() => open({ edit: true })}>
              <Plus />
              添加服务
            </button>
          )}
        </header>
        {page === 9 && <Schedule services={services} api={api} />}
        {data.cards && (
          <div hidden={page !== 10}>
            <Compare services={services} visible={page === 10} api={api} />
          </div>
        )}
        {page === 8 && <Performance api={api} />}
        {page >= 5 && page < 8 && (
          <Catalog
            page={page}
            api={api}
            services={services}
            go={go}
            edit={(seed) => open({ edit: true, seed })}
            start={(s) => execute(s as Service, "start")}
            canStart={!data.error && !pending}
          />
        )}
        {data.error && ![1, 5, 6, 8, 10].includes(page) && (
          <p className="warn">
            Docker 不可用，请检查守护进程和用户权限。{data.error}
          </p>
        )}
        {page === 0 && <HomeLoad api={api} />}
        {(page === 0 || page === 3) && (
          <div className="grid gpu">
            {!data.gpu.length && (
              <p>暂无 GPU 数据 · {data.diagnostic || "正在查询 nvidia-smi"}</p>
            )}
            {data.gpu.map(([id, name, u, t, a]: any[]) => (
              <article key={id}>
                <div className="row">
                  <Cpu />
                  <b>{name.replace(/^NVIDIA /, "")}</b>
                  <span />
                  <small>GPU {id}</small>
                </div>
                <div className="row meter">
                  <b>
                    {(u / 1024).toFixed(1)}{" "}
                    <small>/ {(t / 1024).toFixed(1)} GiB</small>
                  </b>
                  <span />
                  <small>利用率 {a}%</small>
                </div>
                <div className="bar">
                  <div style={{ width: (100 * u) / t + "%" }} />
                </div>
                {page === 3 && (
                  <>
                    <svg viewBox="0 0 300 135">
                      {[0, 25, 50, 75, 100].map((y) => (
                        <path
                          key={y}
                          stroke="#343841"
                          d={"M0 " + (120 - y) + "h300"}
                        />
                      ))}
                      {["#9d8aff", "#49d7ba"].map((c, i) => (
                        <polyline
                          key={i}
                          stroke={c}
                          strokeWidth="2"
                          fill="none"
                          points={samples
                            .map((r, j) =>
                              [
                                (60 - samples.length + j) * 5,
                                120 - (r[id]?.[i] || 0),
                              ].join(","),
                            )
                            .join(" ")}
                        />
                      ))}
                    </svg>
                    <small>紫色 显存占比　绿色 利用率 · 每 4 秒采样</small>
                  </>
                )}
              </article>
            ))}
          </div>
        )}
        {(page === 0 || page === 2) && (
          <>
            <div className="row controls" style={{ marginBottom: 10 }}>
              <h3 style={{ margin: 0 }}>
                {page === 0 ? "模型实例" : "统一入口"}{" "}
                <small>{visible.length}</small>
              </h3>
              <span />
              {page === 0 && (
                <>
                  <button
                    disabled={!!pending || !!data.error}
                    onClick={() => batch("start")}
                  >
                    全部启动
                  </button>
                  <button
                    disabled={!!pending || !!data.error}
                    onClick={() => batch("stop")}
                  >
                    全部停止
                  </button>
                </>
              )}
            </div>
            {visible.map((s) => {
              const up = s.state === "running",
                gateway = s.kind === "gateway";
              return (
                <article key={s.id}>
                  <div className="row">
                    <i className={s.kind}>{gateway ? <Network /> : <Box />}</i>
                    <div>
                      <b>{s.name}</b>
                      <div className="sub">
                        {labels[s.kind]}　·　{s.container}
                      </div>
                    </div>
                    <span />
                    <small className={s.online ? "good" : ""}>
                      <em className={s.online ? "on" : ""} />
                      {s.online
                        ? "端口在线"
                        : up
                          ? "等待端口"
                          : s.state === "absent"
                            ? "未创建"
                            : s.state === "unknown"
                              ? "未知"
                              : "已停止"}
                    </small>
                  </div>
                  <div className="meta">
                    {!gateway && (
                      <>
                        <div>
                          模型别名<b>{s.served_model_name}</b>
                        </div>
                        <div>
                          显存比例<b>{s.mem_fraction}</b>
                        </div>
                        <div>
                          GPU<b>{s.gpus || "全部"}</b>
                        </div>
                      </>
                    )}
                    <div>
                      API 地址
                      <b>
                        http://127.0.0.1:{s.port}/v1{" "}
                        <button
                          title="复制地址"
                          onClick={() =>
                            navigator.clipboard
                              .writeText("http://127.0.0.1:" + s.port + "/v1")
                              .then(() => notify("已复制"))
                          }
                        >
                          <Copy />
                        </button>
                      </b>
                    </div>
                  </div>
                  {gateway && (
                    <p>
                      Web YAML · {s.config_path}
                      。已有网关需重建才会挂载此副本。默认配置无密钥，请仅在可信网络使用。
                    </p>
                  )}
                  <div className="row controls">
                    {(
                      [
                        [
                          up ? "stop" : "start",
                          up ? "停止" : "启动",
                          up ? Square : Play,
                        ],
                        ["restart", "重启", RotateCw],
                        ["logs", "日志", FileText],
                        ["command", "命令", Terminal],
                        ["rebuild", "重建", RefreshCw],
                      ] as const
                    ).map(([a, title, Icon]) => (
                      <button
                        key={a}
                        disabled={
                          !!pending || (!!data.error && a !== "command")
                        }
                        onClick={() => execute(s, a)}
                      >
                        <Icon />
                        {title}
                      </button>
                    ))}
                    {gateway && (
                      <button onClick={() => execute(s, "yaml")}>
                        生成 YAML
                      </button>
                    )}
                    <span />
                    {pending === s.id && "处理中…"}
                    <button onClick={() => open({ edit: true, s })}>
                      <Settings2 />
                      设置
                    </button>
                  </div>
                </article>
              );
            })}
          </>
        )}
        {data.cards && (
          <div hidden={page !== 1}>
            <Chat services={services} />
          </div>
        )}
        {page === 4 && data.cards && (
          <Planner services={services} cards={data.cards} done={done} />
        )}
      </main>
      {dialog && (
        <div className="overlay">
          <article>
            <button
              className="close"
              title="关闭"
              onClick={() => open(undefined)}
            >
              <X />
            </button>
            {dialog.edit ? (
              <Editor
                canStart={!data.error}
                seed={dialog.seed}
                s={dialog.s}
                done={done}
                close={() => open(undefined)}
              />
            ) : (
              <>
                <h2>
                  {dialog.s.name} · {dialog.action}
                </h2>
                <pre>{dialog.text || "暂无输出"}</pre>
              </>
            )}
          </article>
        </div>
      )}
      {message && (
        <button className="toast" onClick={() => notify("")}>
          {message}
          <X />
        </button>
      )}
    </div>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
