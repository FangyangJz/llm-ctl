import LoadTrend from "./LoadTrend";
import { useEffect, useState } from "react";
import { Activity, Clock, Copy, Layers, Zap } from "lucide-react";

type Row = Record<string, any>;
const rate = (n?: number) => (n == null ? "—" : n.toFixed(1));
const latency = (n?: number) =>
  n == null ? "—" : Math.round(n * 1000) + " ms";
const states: Row = {
  ok: "成功",
  error: "失败",
  cancelled: "中断",
  active: "生成中",
};

export function Reading({ r }: { r: Row }) {
  return (
    <small className="reading">
      <Zap size={14} />
      {rate(r.rate)} tok/s　首字 {latency(r.ttft)}　输入 {r.prompt ?? "—"} ·
      输出 {r.output ?? "—"}　{r.seconds.toFixed(2)} s
    </small>
  );
}

function EngineLoad({ e }: { e: Row }) {
  if (e.message)
    return (
      <div className="loadOffline">
        {e.model || e.service} · {e.message}
        {!!e.trend?.length && <LoadTrend points={e.trend} />}
      </div>
    );
  const recent: Row[] = e.trend?.slice(-3) ?? [];
  const speed = recent.at(-1)?.[4] ?? e.throughput;
  const continuous = recent.length === 3 && e.sampled - recent[0][0] < 7;
  const queued = continuous && recent.every((p) => p[2] > 0);
  const busy = Object.keys(recent.at(-1)?.[5] ?? {}).filter(
    (id) => continuous && recent.every((p) => p[5]?.[id] >= 90),
  );
  const pressure = e.kv >= 0.9;
  let tip =
    e.waiting == null
      ? "缺少排队指标"
      : e.waiting > 0
        ? "有请求等待，继续观察"
        : pressure
          ? "KV 缓存余量较少，当前无排队"
          : "当前无排队";
  if (queued && e.waiting > 0) {
    tip = pressure
      ? "可能受 KV 缓存限制，建议缩短历史或降低并发"
      : busy.length && e.kv != null
        ? "可能受 GPU 处理能力限制，请核对模型所在显卡"
        : "持续排队，检查并发上限和长输入预填充";
  }
  const tokens = (n: number) =>
    (n / 10000).toLocaleString("zh-CN", { maximumFractionDigits: 1 });
  return (
    <section className="loadModel">
      <div className="loadTitle">
        <b>{e.model || e.service}</b>
        <small>
          {e.kind} · {new Date(e.sampled * 1000).toLocaleTimeString("zh-CN")}
        </small>
      </div>
      <div className="loadMetrics">
        <div>
          <small>运行中</small>
          <strong>{e.running ?? "—"}</strong>
        </div>
        <div>
          <small>排队中</small>
          <strong className={e.waiting > 0 ? "hot" : ""}>
            {e.waiting ?? "—"}
          </strong>
        </div>
        <div>
          <small>KV Cache 利用率</small>
          <strong className={pressure ? "hot" : ""}>
            {e.kv == null ? "—" : (100 * e.kv).toFixed(1) + "%"}
          </strong>
          {e.kv != null && (
            <div className="loadBar">
              <div style={{ width: Math.min(100, 100 * e.kv) + "%" }} />
            </div>
          )}
          {e.capacity > 0 && e.used != null && (
            <small>
              {tokens(e.used)} / {tokens(e.capacity)} 万 tokens
            </small>
          )}
        </div>
        <div>
          <small>总生成速度</small>
          <strong>{rate(speed)}</strong> <small>tok/s</small>
        </div>
      </div>
      <div className={pressure || e.waiting > 0 ? "hot" : "loadNote"}>
        {tip}
        {busy.length > 0 &&
          " · GPU " + busy.join("、") + " 连续 3 次采样 ≥ 90%"}
      </div>
      <LoadTrend points={e.trend ?? []} />
    </section>
  );
}

export function LoadPanel({ engines }: { engines: Row[] }) {
  return (
    <article className="loadPanel">
      <div className="loadTitle">
        <b>实时推理负载</b>
        <small>引擎直采 · 含外部调用</small>
      </div>
      {engines.map((e) => (
        <EngineLoad key={e.service} e={e} />
      ))}
      {!engines.length && <small>暂无匹配引擎</small>}
      <details>
        <summary>如何判断瓶颈？</summary>
        连续 3 次采样排队且 KV 利用率 ≥ 90% 时，提示缓存压力。缓存有余量、同时有
        GPU 持续繁忙时，提示可能受算力限制。GPU
        为整机采样，其他任务也会影响判断。KV
        是共享缓存，单次请求超出上下文窗口需查看请求错误。生成速度为整个引擎的输出吞吐量，vLLM
        按相邻采样估算。多实例展示最高缓存利用率。
      </details>
    </article>
  );
}

export function HomeLoad({ api }: { api: (path: string) => Promise<Row[]> }) {
  const [rows, setRows] = useState<Row[] | null>();
  useEffect(() => {
    let done = false,
      timer: number;
    async function poll() {
      const result = await api("live").catch(() => null);
      if (!done) {
        setRows(result);
        timer = window.setTimeout(poll, 2500);
      }
    }
    poll();
    return () => {
      done = true;
      clearTimeout(timer);
    };
  }, [api]);
  return rows ? (
    <LoadPanel engines={rows} />
  ) : (
    <article>
      {rows === null ? "实时指标暂不可用" : "正在读取推理负载…"}
    </article>
  );
}

export default function Performance({
  api,
}: {
  api: (path: string) => Promise<any>;
}) {
  const [hours, period] = useState("24"),
    [model, pick] = useState(""),
    [data, update] = useState<Row>(),
    [error, report] = useState(""),
    [copied, copy] = useState(false);
  const base = location.origin + "/v1";
  useEffect(() => {
    let stopped = false,
      timer: number;
    async function refresh() {
      try {
        const next = await api(
          "performance?hours=" + hours + "&model=" + encodeURIComponent(model),
        );
        if (!stopped) {
          update(next);
          report("");
        }
      } catch (e) {
        if (!stopped) report(String(e));
      }
      if (!stopped) timer = window.setTimeout(refresh, 2500);
    }
    refresh();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [hours, model]);
  return (
    <div className="performance">
      <div className="row controls">
        <select
          aria-label="统计时间"
          value={hours}
          onChange={(e) => {
            period(e.target.value);
            pick("");
          }}
        >
          {[1, 24, 168, 720].map((h) => (
            <option key={h} value={h}>
              最近 {h >= 24 ? h / 24 + " 天" : h + " 小时"}
            </option>
          ))}
        </select>
        <select
          aria-label="筛选模型"
          value={model}
          onChange={(e) => pick(e.target.value)}
        >
          <option value="">全部模型</option>
          {Array.from(new Set<string>([...(data?.models || []), model]))
            .filter(Boolean)
            .map((m) => (
              <option key={m}>{m}</option>
            ))}
        </select>
        <span />
        <small>每 2.5 秒更新</small>
      </div>
      {error && <p className="warn">{error}</p>}
      {data && (
        <>
          {!error && <LoadPanel engines={data.engines} />}
          <div className="grid stats">
            <article>
              <small>
                <Activity />
                已结束请求
              </small>
              <h2>{data.count}</h2>
              <small>
                {data.ok} 成功 · {data.failed} 失败 ·{" "}
                {data.count - data.failed - data.ok} 中断
              </small>
            </article>
            <article>
              <small>
                <Layers />
                已记录 Token
              </small>
              <h2>
                {data.measured
                  ? (data.prompt + data.output).toLocaleString()
                  : "—"}
              </h2>
              <small>
                输入 {data.inputs ? data.prompt.toLocaleString() : "—"} · 输出{" "}
                {data.outputs ? data.output.toLocaleString() : "—"}
              </small>
              <small>
                {data.measured} / {data.count} 条返回用量
              </small>
            </article>
            <article>
              <small>
                <Clock />
                首字延迟 P95
              </small>
              <h2>{latency(data.p95)}</h2>
              <small>含思考和工具调用</small>
            </article>
            <article>
              <small>
                <Zap />
                平均生成速度
              </small>
              <h2>
                {rate(data.rate)} <small>tok/s</small>
              </h2>
              <small>按成功流式请求平均</small>
            </article>
          </div>
          <article>
            <div className="row controls">
              <b>本机 API 入口</b>
              <span />
              <button
                onClick={async () => {
                  await navigator.clipboard.writeText(base);
                  copy(true);
                  setTimeout(() => copy(false), 2000);
                }}
              >
                <Copy />
                {copied ? "已复制" : base}
              </button>
            </div>
            <p>
              Web 聊天和本机入口自动统计请求与用量，支持 Chat
              Completions、Completions、Responses 和
              Embeddings。上游未返回的指标显示为 —。
            </p>
          </article>
          <h3>引擎累计 · 含直连和网关流量</h3>
          <article>
            <small>
              从各引擎启动时开始累计，不受时间筛选影响。与上方控制台统计有重叠，请勿相加。
            </small>
            {data.engines?.map((e: Row) => (
              <div key={e.service} className="row">
                <b>{e.model || e.service}</b>
                <span />
                {e.message || (
                  <small>
                    {e.kind === "vllm" ? "成功请求" : "请求"}{" "}
                    {e.count?.toLocaleString() ?? "—"}　输入{" "}
                    {e.prompt?.toLocaleString() ?? "—"}　输出{" "}
                    {e.output?.toLocaleString() ?? "—"} Token
                  </small>
                )}
              </div>
            ))}
            {!data.engines?.length && <p>暂无匹配的本机引擎</p>}
          </article>
          <h3>进行中 · {data.active.length}</h3>
          {data.active.map((r: Row) => (
            <article key={r.started}>
              <b>{r.model}</b>
              <Reading r={r} />
            </article>
          ))}
          <h3>
            最近请求 <small>最多 100 条</small>
          </h3>
          <article className="requests">
            {!data.rows.length ? (
              <p>暂无请求。发送一条聊天消息后，这里会显示性能数据。</p>
            ) : (
              <table>
                <thead>
                  <tr>
                    {[
                      "时间",
                      "模型 / 来源",
                      "首字",
                      "tok/s",
                      "输入 / 输出",
                      "耗时",
                      "状态",
                    ].map((t) => (
                      <th key={t}>{t}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {data.rows.map((r: Row) => (
                    <tr key={r.started}>
                      <td>
                        {new Date(r.started * 1000).toLocaleString("zh-CN")}
                      </td>
                      <td>
                        {r.model}
                        <br />
                        <small>
                          {r.source} · {r.service}
                        </small>
                      </td>
                      <td>{latency(r.ttft)}</td>
                      <td>{rate(r.rate)}</td>
                      <td>
                        {r.prompt ?? "—"} / {r.output ?? "—"}
                      </td>
                      <td>{r.seconds.toFixed(2)} s</td>
                      <td className={r.state === "ok" ? "good" : "warn"}>
                        {states[r.state]}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </article>
        </>
      )}
    </div>
  );
}
