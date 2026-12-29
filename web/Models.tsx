import { useEffect, useState, useRef } from "react";
import { Play, Square, Clock, Box } from "lucide-react";
import Markdown from "react-markdown";
import gfm from "remark-gfm";
import { Reading } from "./Performance";
import { readChat } from "./stream";

type Row = Record<string, any>;
type Props = {
  services: Row[];
  api: (path: string, data?: unknown) => Promise<any>;
};
function RuleCard({
  s,
  info,
  save,
}: {
  s: Row;
  info: Row;
  save: (rule: Row) => Promise<void>;
}) {
  const [draft, set] = useState<Row>(),
    [busy, wait] = useState(false);
  const rule = draft || info.rule;
  const toggle = (name: string, title: string) => (
    <label className="row">
      <input
        type="checkbox"
        checked={rule[name]}
        onChange={(e) => set({ ...rule, [name]: e.target.checked })}
      />
      {title}
    </label>
  );
  return (
    <article>
      <div className="row controls">
        <i>
          <Box />
        </i>
        <b>{s.name}</b>
        <span />
        <small className={info.rule.enabled ? "good" : ""}>
          {info.rule.enabled ? "策略已启用" : "手动管理"}
        </small>
      </div>
      <p>
        {s.served_model_name} · {info.owned ? "自动启动" : "未托管"} ·{" "}
        {info.active} 个请求
        {info.owned && !info.active ? " · 空闲 " + info.idle + " 秒" : ""}
      </p>
      {toggle("enabled", "请求到达时自动加载")}
      {rule.enabled && (
        <>
          <div className="grid">
            <label>
              空闲卸载（分钟，0 关闭）
              <input
                type="number"
                min={0}
                max={1440}
                value={rule.minutes}
                onChange={(e) => set({ ...rule, minutes: +e.target.value })}
              />
            </label>
            <label>
              就绪超时（秒）
              <input
                type="number"
                min={10}
                max={3600}
                value={rule.timeout}
                onChange={(e) => set({ ...rule, timeout: +e.target.value })}
              />
            </label>
          </div>
          {toggle("check", "加载前检查可用显存")}
          {rule.check && (
            <div className="row controls">
              <small>
                GPU {s.gpus || "0（默认估算）"} · 目标占比{" "}
                {Number(s.mem_fraction) * 100}%
              </small>
              <span />
              <label>
                额外预留 GiB{" "}
                <input
                  type="number"
                  min={0}
                  step={0.5}
                  value={rule.reserve}
                  onChange={(e) => set({ ...rule, reserve: +e.target.value })}
                />
              </label>
            </div>
          )}
          {toggle(
            "pressure",
            "同卡其他模型显存不足时，允许卸载此模型（空闲至少 30 秒）",
          )}
        </>
      )}
      {draft && (
        <div className="row">
          <span />
          <button disabled={busy} onClick={() => set(undefined)}>
            取消
          </button>
          <button
            className="primary"
            disabled={busy}
            onClick={async () => {
              if (
                rule.enabled &&
                (rule.pressure || rule.minutes) &&
                !confirm(
                  "自动停止可能中断绕过 Web 入口的请求。确认允许自动卸载 " +
                    s.name +
                    "？",
                )
              )
                return;
              wait(true);
              try {
                await save(rule);
                set(undefined);
              } finally {
                wait(false);
              }
            }}
          >
            保存策略
          </button>
        </div>
      )}
    </article>
  );
}

export function Schedule({ services, api }: Props) {
  const [data, update] = useState<Row>();
  async function refresh() {
    update(await api("scheduler"));
  }
  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, 3000);
    return () => clearInterval(timer);
  }, []);
  return (
    <div className="policies">
      <article>
        <b>仅管理本次 Web 进程自动启动的模型</b>
        <p>
          Web 聊天、模型对比和本机 /v1
          请求可触发加载。通过网关时需匹配唯一的模型别名，网关本身需在线。手动启动的容器不会被自动停止。
        </p>
        <p className="warn">
          直连引擎或原网关的流量无法检测。若有其他客户端绕过
          Web，请关闭自动卸载。修改服务配置后请重新确认策略。
        </p>
      </article>
      {services.map(
        (s) =>
          data?.policies[s.id] && (
            <RuleCard
              key={s.id}
              s={s}
              info={data.policies[s.id]}
              save={async (rule) => {
                await api("scheduler/" + encodeURIComponent(s.id), rule);
                await refresh();
              }}
            />
          ),
      )}
      <h3>本次运行记录</h3>
      <article>
        {!data?.events.length && <small>暂无调度事件</small>}
        {data?.events.map((e: Row, i: number) => (
          <p key={i}>
            <Clock size={13} /> {new Date(e.time * 1000).toLocaleTimeString()}　
            {e.sid} · {e.text}
          </p>
        ))}
      </article>
    </div>
  );
}

export function Compare({
  services,
  visible,
  api,
}: Props & { visible: boolean }) {
  const models = services.filter(
    (s) => s.kind !== "gateway" && s.served_model_name,
  );
  const [chosen, choose] = useState<string[]>(() =>
      models.slice(0, 2).map((s) => s.id),
    ),
    [question, type] = useState(""),
    [parallel, mode] = useState(false),
    [limit, cap] = useState(512),
    [temp, setTemp] = useState(0),
    [results, show] = useState<Row>({}),
    [busy, wait] = useState(false);
  const cancel = useRef<AbortController | null>(null);
  const selected = models.filter((m) => chosen.includes(m.id));
  async function run() {
    const ctrl = new AbortController();
    cancel.current = ctrl;
    wait(true);
    show(
      Object.fromEntries(
        selected.map((m) => [m.id, { name: m.name, status: "等待中" }]),
      ),
    );
    async function ask(s: Row) {
      let content = "",
        reason = "",
        metrics: Row | undefined;
      function render(status: string, error?: string) {
        show((old) => ({
          ...old,
          [s.id]: { name: s.name, status, content, reason, metrics, error },
        }));
      }
      if (ctrl.signal.aborted) {
        render("已取消");
        return;
      }
      render("请求中");
      try {
        const res = await fetch("/api/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Ctl": "1" },
          signal: ctrl.signal,
          body: JSON.stringify({
            service: s.id,
            model: s.served_model_name,
            messages: [{ role: "user", content: question }],
            max_tokens: limit,
            temperature: temp,
            top_p: 1,
          }),
        });
        await readChat(res, (packet) => {
          const d = packet.choices?.[0]?.delta;
          content += d?.content || "";
          reason += d?.reasoning_content || d?.reasoning || "";
          if (packet.ctl) metrics = packet.ctl;
          render("生成中");
        });
        if (!content && !reason) throw Error("模型返回空内容");
        render("已完成");
      } catch (e) {
        if (ctrl.signal.aborted) render("已取消");
        else render("失败", String(e));
      }
    }
    try {
      if (parallel) await Promise.all(selected.map(ask));
      else for (const s of selected) await ask(s);
    } finally {
      wait(false);
    }
  }
  return (
    <div className="compare">
      <article>
        <h2>同题对比</h2>
        <p>
          直连 2–4
          个服务。顺序执行可减少资源争用，首字延迟包含按需加载时间。离线模型需先配置自动加载。
        </p>
        <div className="row controls">
          {models.map((m) => (
            <button
              key={m.id}
              disabled={
                busy || (!chosen.includes(m.id) && selected.length >= 4)
              }
              className={chosen.includes(m.id) ? "active" : ""}
              aria-pressed={chosen.includes(m.id)}
              onClick={() =>
                choose(
                  chosen.includes(m.id)
                    ? chosen.filter((id) => id !== m.id)
                    : [...chosen, m.id],
                )
              }
            >
              <em className={m.online ? "on" : ""} />
              {m.name}
            </button>
          ))}
        </div>
        <textarea
          rows={4}
          placeholder="输入要同时发给各个模型的问题"
          value={question}
          disabled={busy}
          onChange={(e) => type(e.target.value)}
        />
        <div className="row controls">
          <label>
            执行方式
            <select
              disabled={busy}
              value={parallel ? "parallel" : "serial"}
              onChange={(e) => mode(e.target.value === "parallel")}
            >
              <option value="serial">顺序执行</option>
              <option value="parallel">并行执行</option>
            </select>
          </label>
          <label>
            最大输出 Token
            <input
              disabled={busy}
              type="number"
              value={limit}
              min={1}
              max={131072}
              onChange={(e) => cap(+e.target.value)}
            />
          </label>
          <label>
            温度
            <input
              type="number"
              disabled={busy}
              value={temp}
              min={0}
              max={2}
              step={0.1}
              onChange={(e) => setTemp(+e.target.value)}
            />
          </label>
          <span />
          {busy ? (
            <button onClick={() => cancel.current?.abort()}>
              <Square />
              停止
            </button>
          ) : (
            <button
              className="primary"
              disabled={
                !question.trim() ||
                selected.length < 2 ||
                !Number.isInteger(limit) ||
                limit < 1 ||
                limit > 131072 ||
                temp < 0 ||
                temp > 2
              }
              onClick={run}
            >
              <Play />
              开始对比
            </button>
          )}
        </div>
      </article>
      <div className="grid">
        {Object.entries(results).map(([id, r]) => (
          <article key={id}>
            <div className="row">
              <b>{r.name}</b>
              <span />
              <small>{r.status}</small>
            </div>
            {r.metrics && <Reading r={r.metrics} />}
            {r.error && <p className="warn">{r.error}</p>}
            {r.reason && (
              <details>
                <summary>思考过程</summary>
                {r.reason}
              </details>
            )}
            <section>
              <Markdown
                skipHtml
                remarkPlugins={[gfm]}
                components={{ img: () => null }}
              >
                {r.content}
              </Markdown>
            </section>
          </article>
        ))}
      </div>
      {visible && <History api={api} busy={busy} />}
    </div>
  );
}

function History({ api, busy }: { api: Props["api"]; busy: boolean }) {
  const [hours, set] = useState("24"),
    [rows, update] = useState<Row[]>([]);
  useEffect(() => {
    let stale = false;
    if (!busy)
      api("performance?hours=" + hours).then((d) => {
        if (!stale) update(d.comparison || []);
      });
    return () => {
      stale = true;
    };
  }, [hours, busy]);
  return (
    <>
      <div className="row controls">
        <h3>历史性能对比</h3>
        <span />
        <select
          value={hours}
          aria-label="对比范围"
          onChange={(e) => set(e.target.value)}
        >
          {[1, 24, 168, 720].map((h) => (
            <option key={h} value={h}>
              最近 {h >= 24 ? h / 24 + " 天" : h + " 小时"}
            </option>
          ))}
        </select>
      </div>
      <p>
        按模型和服务统计，包含不同问题、冷启动及并发请求。速度样本仅含可测速的成功请求。
      </p>
      <article className="requests">
        {!rows.length ? (
          <p>暂无历史请求</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>模型</th>
                <th>服务</th>
                <th>成功 / 请求</th>
                <th>首字 P95</th>
                <th>平均 tok/s</th>
                <th>速度样本</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  <td>{r.model}</td>
                  <td>{r.service}</td>
                  <td>
                    {r.ok} / {r.count}
                  </td>
                  <td>
                    {r.p95 == null ? "—" : Math.round(r.p95 * 1000) + " ms"}
                  </td>
                  <td>{r.rate?.toFixed(1) ?? "—"}</td>
                  <td>{r.samples}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </article>
    </>
  );
}
