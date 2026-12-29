import { useState, useEffect } from "react";
import {
  Search,
  Download,
  Box,
  RefreshCw,
  Pause,
  Play,
  Plus,
  ExternalLink,
} from "lucide-react";

type Row = Record<string, any>;
type Props = {
  page: number;
  api: (path: string, data?: unknown) => Promise<any>;
  services: Row[];
  go: (page: number) => void;
  edit: (seed: Row) => void;
  start: (s: Row) => void;
  canStart: boolean;
};
const states: Row = {
  waiting: "等待中",
  running: "下载或校验中",
  done: "已完成",
  pausing: "正在暂停",
  paused: "已暂停",
  error: "下载失败",
};
const sources: Row = {
  hf: "Hugging Face",
  ms: "ModelScope",
  cache: "本地缓存",
};
const bytes = (n: number) =>
  n >= 2 ** 30
    ? (n / 2 ** 30).toFixed(2) + " GiB"
    : (n / 2 ** 20).toFixed(2) + " MiB";

function sortedResults(rows: Row[], order: string) {
  if (!order) return rows;
  const [field, direction] = order.split("-");
  const value = (row: Row) =>
    field === "downloads" ? row.downloads : Date.parse(row.updated_at);
  return [...rows].sort((a, b) => {
    const x = value(a),
      y = value(b);
    if (!Number.isFinite(x)) return Number.isFinite(y) ? 1 : 0;
    if (!Number.isFinite(y)) return -1;
    return direction === "asc" ? x - y : y - x;
  });
}

export default function Catalog({
  page,
  api,
  services,
  go,
  edit,
  start,
  canStart,
}: Props) {
  const [source, choose] = useState("hf"),
    [q, type] = useState(""),
    [order, setOrder] = useState(""),
    [results, set] = useState<Row[]>(),
    [jobs, update] = useState<Row[]>([]),
    [library, load] = useState<Row>({ models: [] }),
    [busy, wait] = useState(false),
    [preview, show] = useState<Row>(),
    [error, report] = useState(""),
    [filter, filterBy] = useState("");
  const refresh = async () => {
    const [lib, list] = await Promise.all([api("library"), api("downloads")]);
    load(lib);
    update(list);
  };
  useEffect(() => {
    report("");
    show(undefined);
    refresh();
    if (page === 6) {
      const id = setInterval(refresh, 1800);
      return () => clearInterval(id);
    }
  }, [page]);
  async function run(fn: () => Promise<void>) {
    report("");
    wait(true);
    try {
      await fn();
    } catch (e) {
      report(String(e));
    } finally {
      wait(false);
    }
  }
  function seed(m: Row) {
    let port = 30001;
    while (services.some((s) => s.port === port)) port++;
    const kind = m.cache.includes("/vLLM") ? "vllm" : "sglang";
    const alias = m.repo
      .split("/")
      .pop()
      .toLowerCase()
      .replace(/[^a-z0-9.-]/g, "-");
    const id = "local-" + port;
    edit({
      id,
      kind,
      name: m.repo.split("/").pop(),
      container: "llm-" + crypto.randomUUID().slice(0, 12),
      port,
      cache_dir: m.cache,
      model_path: m.model_path,
      served_model_name: services.some((s) => s.served_model_name === alias)
        ? alias + "-" + port
        : alias,
      shm: "16g",
      mem_fraction: "0.5",
      tp: "1",
      image:
        kind === "vllm" ? "vllm/vllm-openai:latest" : "lmsysorg/sglang:latest",
    });
  }
  const local = library.models.filter((m: Row) =>
    m.repo.toLowerCase().includes(filter.toLowerCase()),
  );
  return (
    <div className="catalog">
      <div className="row storage">
        <Box />
        <small>
          {library.folder}　
          {library.free != null && "可用 " + bytes(library.free)}
        </small>
        <span />
        <button title="重新扫描" onClick={refresh}>
          <RefreshCw />
        </button>
      </div>
      {error && <p className="warn">{error}</p>}
      {page === 5 && (
        <>
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              run(async () => {
                show(undefined);
                set(
                  await api(
                    "search?source=" +
                      source +
                      "&q=" +
                      encodeURIComponent(q.trim()),
                  ),
                );
              });
            }}
          >
            <select
              value={source}
              disabled={busy}
              onChange={(e) => {
                choose(e.target.value);
                set(undefined);
                show(undefined);
              }}
            >
              <option value="hf">Hugging Face</option>
              <option value="ms">ModelScope</option>
            </select>
            <input
              placeholder="搜索模型名称或组织 / 模型 ID"
              value={q}
              onChange={(e) => type(e.target.value)}
            />
            <button disabled={!q.trim() || busy} className="primary">
              <Search />
              {busy ? "查询中" : "搜索"}
            </button>
          </form>
          {!results && (
            <article>
              <h2>从公开仓库查找模型</h2>
              <p>
                支持根目录包含配置和 Safetensors
                权重的仓库。选择模型后先预览下载清单。
              </p>
              <div className="row">
                {["Qwen", "DeepSeek", "Nemotron", "NVFP4"].map((k) => (
                  <button key={k} onClick={() => type(k)}>
                    {k}
                  </button>
                ))}
              </div>
            </article>
          )}
          {preview && (
            <article className="preview">
              <h2>{preview.repo}</h2>
              <p>
                {sources[source]} · {preview.files.length} 个文件 ·{" "}
                {bytes(preview.total)} · {preview.revision.slice(0, 12)}
              </p>
              <details>
                <summary>查看下载清单</summary>
                {preview.files.map((f: Row) => (
                  <div className="row" key={f.name}>
                    {f.name}
                    <span />
                    {bytes(f.size)}
                  </div>
                ))}
              </details>
              <p>
                请先核对模型许可证和来源。下载包含仓库中的 Python
                文件，默认不启用远程代码。
              </p>
              <div className="row">
                <button disabled={busy} onClick={() => show(undefined)}>
                  取消
                </button>
                <button
                  className="primary"
                  disabled={busy || preview.total > library.free}
                  onClick={() =>
                    run(async () => {
                      await api(
                        "downloads?total=" +
                          preview.total +
                          "&revision=" +
                          encodeURIComponent(preview.revision),
                        { source, repo: preview.repo },
                      );
                      go(6);
                    })
                  }
                >
                  <Download />
                  {preview.total > library.free ? "空间不足" : "确认下载"}
                </button>
              </div>
            </article>
          )}
          {results && !preview && (
            <>
              <div className="row">
                <h3>搜索结果 · {results.length}</h3>
                <span />
                <select
                  aria-label="当前结果排序"
                  value={order}
                  onChange={(e) => setOrder(e.target.value)}
                >
                  <option value="">默认排序</option>
                  <option value="downloads-desc">下载次数从多到少</option>
                  <option value="downloads-asc">下载次数从少到多</option>
                  <option value="updated-desc">更新日期从新到旧</option>
                  <option value="updated-asc">更新日期从旧到新</option>
                </select>
              </div>
              {sortedResults(results, order).map((m) => {
                const updated = Date.parse(m.updated_at);
                const exists = library.models.some(
                  (x: Row) => x.repo.toLowerCase() === m.repo.toLowerCase(),
                );
                const known = jobs.some(
                  (x) => x.repo === m.repo && x.source === source,
                );
                return (
                  <article key={m.repo}>
                    <div className="row">
                      <b>{m.repo}</b>
                      <a
                        target="_blank"
                        rel="noreferrer"
                        title="查看模型说明"
                        href={
                          (source === "hf"
                            ? "https://huggingface.co/"
                            : "https://modelscope.cn/models/") + m.repo
                        }
                      >
                        <ExternalLink size={16} />
                      </a>
                      <span />
                      {exists ? (
                        <button onClick={() => go(7)}>本地已有</button>
                      ) : known ? (
                        <button onClick={() => go(6)}>查看任务</button>
                      ) : (
                        <button
                          disabled={busy}
                          onClick={() =>
                            run(async () =>
                              show({
                                repo: m.repo,
                                ...(await api("preview", {
                                  repo: m.repo,
                                  source,
                                })),
                              }),
                            )
                          }
                        >
                          <Download />
                          预览下载
                        </button>
                      )}
                    </div>
                    <small className="model-meta">
                      {m.task && <span>{m.task}</span>}
                      <span>下载 {m.downloads?.toLocaleString() ?? "—"}</span>
                      <span>
                        更新{" "}
                        {Number.isFinite(updated)
                          ? new Date(updated).toLocaleDateString("zh-CN")
                          : "—"}
                      </span>
                      {m.size ? <span>{bytes(m.size)}</span> : null}
                    </small>
                  </article>
                );
              })}
            </>
          )}
        </>
      )}
      {page === 6 && (
        <>
          <h3>下载任务 · {jobs.length}</h3>
          {!jobs.length && (
            <article>
              <p>还没有下载任务</p>
              <button onClick={() => go(5)}>发现模型</button>
            </article>
          )}
          {jobs.map((j) => {
            const pct = Math.min(100, (j.done * 100) / j.total),
              pause = ["running", "waiting"].includes(j.state);
            return (
              <article key={j.key}>
                <div className="row">
                  <b>{j.repo}</b>
                  <span />
                  <small>{states[j.state]}</small>
                </div>
                <p>
                  {sources[j.source]}　{j.current}
                </p>
                <div className="bar">
                  <div style={{ width: pct + "%" }} />
                </div>
                <p>
                  {bytes(j.done)} / {bytes(j.total)} · {pct.toFixed(1)}%
                </p>
                {j.error && <p className="warn">{j.error}</p>}
                {j.state === "done" ? (
                  <button onClick={() => go(7)}>查看本地模型</button>
                ) : (
                  <button
                    disabled={busy || j.state === "pausing"}
                    onClick={() =>
                      run(async () => {
                        await api(
                          "downloads/" +
                            j.key +
                            "/" +
                            (pause ? "pause" : "resume"),
                          {},
                        );
                        await refresh();
                      })
                    }
                  >
                    {pause ? <Pause /> : <Play />}
                    {pause ? "暂停" : "继续"}
                  </button>
                )}
              </article>
            );
          })}
        </>
      )}
      {page === 7 && (
        <>
          <div className="row">
            <input
              placeholder="筛选本地模型"
              value={filter}
              onChange={(e) => filterBy(e.target.value)}
            />
            <button onClick={() => go(5)}>
              <Plus />
              发现模型
            </button>
          </div>
          <h3>可用快照 · {local.length}</h3>
          {local.map((m: Row) => {
            const svc = services.find(
              (s) =>
                s.kind !== "gateway" &&
                (s.model_path === m.repo || s.model_path === m.model_path) &&
                s.cache_dir === m.cache,
            );
            return (
              <article key={m.cache + m.model_path}>
                <div className="row">
                  <i>
                    <Box />
                  </i>
                  <b>{m.repo}</b>
                  <span />
                  <small>{bytes(m.size)}</small>
                </div>
                <p>
                  {sources[m.source]} · {m.revision.slice(0, 12)} · {m.cache}
                </p>
                <div className="row">
                  {svc && (
                    <small>
                      {svc.name} · {svc.online ? "端口在线" : svc.state}
                    </small>
                  )}
                  <span />
                  <button onClick={() => seed(m)}>
                    <Plus />
                    {svc ? "另建服务" : "配置加载"}
                  </button>
                  {svc &&
                    (svc.online || svc.state === "running" ? (
                      <button onClick={() => go(0)}>管理服务</button>
                    ) : (
                      <button
                        className="primary"
                        disabled={!canStart}
                        onClick={() => start(svc)}
                      >
                        <Play />
                        启动
                      </button>
                    ))}
                </div>
              </article>
            );
          })}
        </>
      )}
    </div>
  );
}
