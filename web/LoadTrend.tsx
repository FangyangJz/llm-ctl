import { useState } from "react";

type Point = [
  number,
  number | null,
  number | null,
  number | null,
  number | null,
  Record<string, number>?,
];
const baseTracks = [
  ["运行中", "#b6a7ff"],
  ["排队中", "#ffb672"],
  ["KV Cache", "#62d8c4"],
  ["生成 tok/s", "#77baff"],
];
const clock = (t: number) =>
  new Date(t * 1000).toLocaleTimeString("zh-CN", { hour12: false });
const label = (n: number | null | undefined, i: number) =>
  n == null
    ? "—"
    : i >= 5
      ? n + "%"
      : i === 3
        ? (n * 100).toFixed(1) + "%"
        : i === 4
          ? n.toFixed(1)
          : String(n);

export default function LoadTrend({ points }: { points: Point[] }) {
  const [minutes, setMinutes] = useState(15);
  const [cursor, select] = useState<number | null>(null);
  if (points.length < 2) return <small>正在积累趋势数据…</small>;
  const end = points[points.length - 1][0];
  const start = Math.max(points[0][0], end - minutes * 60);
  const span = Math.max(1, end - start);
  const data = points.filter((p) => p[0] >= start);
  const gpuIds = [
    ...new Set(data.flatMap((p) => Object.keys(p[5] ?? {}))),
  ].sort((a, b) => Number(a) - Number(b));
  const tracks = [
    ...baseTracks,
    ...gpuIds.map((id, j) => [
      "GPU " + id + " 利用率",
      ["#f594c6", "#eed477", "#91ceff"][j % 3],
    ]),
  ];
  const x = (t: number) => (1000 * (t - start)) / span;
  const focus = cursor == null ? end : start + cursor * span;
  const point = data.reduce((a, b) =>
    Math.abs(a[0] - focus) < Math.abs(b[0] - focus) ? a : b,
  );
  const gap = Math.abs(point[0] - focus) > 4;
  const bands: { from: number; to: number }[] = [];
  for (const p of data) {
    if (!p[2]) continue;
    const last = bands.at(-1);
    if (last && p[0] - last.to < 3.5) last.to = p[0];
    else bands.push({ from: p[0], to: p[0] });
  }
  return (
    <div className="trend">
      <div className="trendHead">
        <b>负载趋势</b>
        <small>{bands.length ? "橙色区间有排队" : "采样期间无排队记录"}</small>
        <div>
          {[5, 15, 60].map((m) => (
            <button
              key={m}
              aria-pressed={m === minutes}
              onClick={() => {
                setMinutes(m);
                select(null);
              }}
            >
              {m} 分钟
            </button>
          ))}
        </div>
      </div>
      <div className="trendRows" onPointerLeave={() => select(null)}>
        {tracks.map(([name, color], index) => {
          const i = index + 1;
          const percent = i === 3 || i >= 5;
          const read = (p: Point) =>
            i >= 5 ? p[5]?.[gpuIds[i - 5]] : p[i as 1 | 2 | 3 | 4];
          const max =
            i >= 5
              ? 100
              : i === 3
                ? 1
                : Math.max(1, ...data.map((p) => read(p) ?? 0));
          const y = (v: number) => 54 - (48 * v) / max;
          let path = "";
          data.forEach((p, k) => {
            const v = read(p);
            if (v == null) return;
            const prev = data[k - 1];
            const move = !prev || read(prev) == null || p[0] - prev[0] > 7;
            path +=
              (move ? "M" : "L") + x(p[0]).toFixed(2) + " " + y(v).toFixed(2);
          });
          const value = read(point);
          return (
            <div key={name} className="trendRow">
              <div>
                <small>{name}</small>
                <b style={{ color }}>{gap ? "—" : label(value, i)}</b>
              </div>
              <svg
                role="img"
                aria-label={name + " 趋势"}
                viewBox="0 0 1000 60"
                preserveAspectRatio="none"
                onPointerMove={(event) => {
                  const rect = event.currentTarget.getBoundingClientRect();
                  select(
                    Math.min(
                      1,
                      Math.max(0, (event.clientX - rect.left) / rect.width),
                    ),
                  );
                }}
              >
                {bands.map((b) => (
                  <rect
                    key={b.from}
                    x={Math.max(0, x(b.from - 1.25))}
                    y="0"
                    width={Math.max(2, x(b.to + 1.25) - x(b.from - 1.25))}
                    height="60"
                    fill="#ff983d"
                    opacity=".16"
                  />
                ))}
                <path
                  d="M0 54H1000 M250 0V60 M500 0V60 M750 0V60"
                  stroke="#343640"
                  fill="none"
                />
                {percent && (
                  <path
                    d="M0 10.8H1000"
                    stroke="#ffb672"
                    strokeDasharray="5 6"
                    opacity=".7"
                  />
                )}
                <path
                  d={path}
                  stroke={color}
                  fill="none"
                  strokeWidth="1.8"
                  vectorEffect="non-scaling-stroke"
                  strokeLinejoin="round"
                />
                <path
                  d={"M" + x(gap ? focus : point[0]) + " 0V60"}
                  stroke="#ddd"
                  opacity=".6"
                  vectorEffect="non-scaling-stroke"
                />
                {!gap && value != null && (
                  <circle cx={x(point[0])} cy={y(value)} r="3.5" fill={color} />
                )}
              </svg>
              <small>
                {percent ? "100%" : Math.ceil(max)}
                <br />0
              </small>
            </div>
          );
        })}
        <div className="trendAxis">
          <span>{clock(start)}</span>
          <b>{cursor == null ? "最新" : gap ? "无采样" : clock(point[0])}</b>
          <span>{clock(end)}</span>
        </div>
      </div>
      <small>悬停对照同一时刻 · KV 和 GPU 虚线为 90% · GPU 为整卡利用率</small>
    </div>
  );
}
