#!/usr/bin/env python3
"""
llm-ctl 智能容量规划器 v0.2
============================
输入: 想在某张 GPU 上跑哪些模型、目标并发、想留多少显存余量
输出: 可行方案(上下文/并发/fraction/显存预测/启动参数) + 权衡前沿曲线

用法:
  python3 planner.py                              # 默认场景: PRO 6000 + qwen4 + cascade3
  python3 planner.py --headroom 8                  # 指定显存余量(GiB)
  python3 planner.py --models qwen4                # 单模型规划
  python3 planner.py --qwen4-conc 20               # 指定并发
  python3 planner.py --frontier                    # 只看两模型上下文权衡曲线
  python3 planner.py --dump-profiles               # 导出模型档案供修改

口径: GiB(1024^3)。qwen4 为 2026-12-29 SGLang 日志实测(verified=True);
cascade 的 kv_bytes_per_token 为估算(待 vLLM 启动日志校正), 误差 ±10-15%。
"""
import argparse
import json
import os
import sys

GIB = 1024 ** 3

GPUS = {
    "pro6000": ("RTX PRO 6000 Blackwell 96GB", 97887 / 1024),   # ≈95.59 GiB
    "5060ti":  ("RTX 5060 Ti 16GB", 16380 / 1024),               # ≈15.99 GiB
}

DEFAULT_PROFILES = {
    "qwen4": {
        "model_id": "nvidia/Qwen4-35B-A3B-NVFP4",
        "engine": "sglang",
        "served_model_name": "qwen4-35b-a3b",
        "weights_gib": 43.24,          # 日志: Load weight end mem usage=43.24 GB
        "kv_bytes_per_token": 10238,   # 日志: 4.42GiB / 464320 tokens (fp8, 10个全注意力层)
        "state_gib_per_req": 0.31,     # 日志: mamba 5槽/请求 × 62MB
        "state_slots_per_req": 5,
        "overhead_gib": 3.5,           # CUDA graph + 激活 + 碎片
        "native_context": 1048576,
        "verified": True,
    },
    "cascade3": {
        "model_id": "Xylolabs/Nemotron-Labs-Cascade-3-30B-A3B-NVFP4",
        "engine": "vllm",
        "served_model_name": "cascade-3",
        "weights_gib": 20.9,
        "kv_bytes_per_token": 68157,   # ⚠️估算: 16.62GiB/262144, 待启动日志校正
        "state_gib_per_req": 0.0,
        "state_slots_per_req": 0,
        "overhead_gib": 2.5,
        "native_context": 1048576,
        "verified": False,
    },
}

MIN_USEFUL_CTX = 8192


def load_profiles():
    profiles = {k: dict(v) for k, v in DEFAULT_PROFILES.items()}
    path = os.path.expanduser("~/.config/llm-ctl/profiles.json")
    if os.path.exists(path):
        try:
            with open(path) as f:
                for k, v in json.load(f).items():
                    profiles[k] = {**profiles.get(k, {}), **v}
        except Exception as e:
            print(f"⚠️ profiles.json 解析失败, 用内置档案: {e}", file=sys.stderr)
    return profiles


def model_need(prof, ctx, conc):
    """(kv_gib, state_gib, fixed_gib, total_gib)"""
    kv = ctx * prof["kv_bytes_per_token"] / GIB
    st = conc * prof["state_gib_per_req"]
    fixed = prof["weights_gib"] + prof["overhead_gib"] + st
    return kv, st, fixed, fixed + kv


def max_context(prof, budget_gib, conc):
    """该模型可占预算(GiB)下, conc 并发能撑起的最大上下文"""
    room = budget_gib - prof["weights_gib"] - prof["overhead_gib"] - conc * prof["state_gib_per_req"]
    return max(0, int(room * GIB / prof["kv_bytes_per_token"])) if room > 0 else 0


def engine_flags(prof, ctx, conc, fraction):
    if prof["engine"] == "sglang":
        extra = f"--context-length {ctx} --max-running-requests {conc}"
        if prof["state_slots_per_req"]:
            extra += f" --max-mamba-cache-size {max(8, conc * prof['state_slots_per_req'] + 4)}"
        return round(fraction, 3), extra
    return round(fraction, 3), f"--max-model-len {ctx} --max-num-seqs {conc}"


def allocate(order, protect, concs, profiles, gpu_gib, headroom):
    """按 order 顺序分配预算。protect 中的模型保原生上下文(放不下→方案不可行);
    其余模型按剩余预算自动挤压到最大可行上下文。"""
    avail = gpu_gib - headroom
    rows, notes, used, feasible = [], [], 0.0, True
    # 受保护模型优先分配(先认领原生预算), 未保护模型吃剩余挤压
    order2 = [m for m in order if m in protect] + [m for m in order if m not in protect]
    for mk in order2:
        prof, conc = profiles[mk], concs.get(mk, 8)
        left = avail - used
        if mk in protect:
            ctx = prof["native_context"]
            if used + model_need(prof, ctx, conc)[3] > avail:
                feasible = False
                notes.append(f"{mk} 原生上下文需 {model_need(prof, ctx, conc)[3]:.1f}GiB, "
                             f"剩余预算 {max(left, 0):.1f}GiB → 缺口 {used + model_need(prof, ctx, conc)[3] - avail:.1f}GiB")
        else:
            ctx = min(prof["native_context"], max_context(prof, left, conc))
            if ctx < MIN_USEFUL_CTX:
                notes.append(f"{mk} 剩余预算不足, 仅能分配 {ctx:,} tokens (低于实用线 {MIN_USEFUL_CTX})")
                feasible = False
        kv, st, fixed, tot = model_need(prof, ctx, conc)
        used += tot
        frac, flags = engine_flags(prof, ctx, conc, tot / gpu_gib)
        rows.append(dict(model=mk, engine=prof["engine"], ctx=ctx, conc=conc, fraction=frac,
                         total_gib=tot, kv_gib=kv, state_gib=st, fixed_gib=fixed,
                         verified=prof["verified"], flags=flags))
    return dict(feasible=feasible, rows=rows, notes=notes, used_gib=used,
                avail_gib=avail, headroom_gib=headroom)


def print_plan(title, desc, plan, gpu_name):
    print(f"\n{'═' * 74}")
    print(f"{title}: {desc}   {'✅ 可行' if plan['feasible'] else '❌ 不可行'}")
    print(f"{'═' * 74}")
    for n in plan["notes"]:
        print(f"  · {n}")
    for r in plan["rows"]:
        if r["ctx"] <= 0:
            print(f"  {r['model']:<9} [{r['engine']:<6}] ⛔ 预算耗尽, 无法容纳(权重就要 {r['fixed_gib']:.1f}GiB)")
            continue
        v = "" if r["verified"] else " ⚠️估算"
        print(f"  {r['model']:<9} [{r['engine']:<6}] 上下文 {r['ctx']:>9,}  并发 {r['conc']:>3}"
              f"  fraction {r['fraction']:.3f}  显存≈{r['total_gib']:5.1f}GiB{v}")
        print(f"            (权重+固定 {r['fixed_gib']:.1f} + KV {r['kv_gib']:.1f} + 状态 {r['state_gib']:.1f})"
              f"   mem_fraction={r['fraction']}")
        print(f"            {r['flags']}")
    if plan["rows"] and any(r["ctx"] > 0 for r in plan["rows"]):
        print(f"  合计 {plan['used_gib']:.1f} / 预算 {plan['avail_gib']:.1f} GiB"
              f"  (卡 {gpu_name}, 预留余量 {plan['headroom_gib']:.0f}GiB)")


FRONTIER_STEPS = (65536, 131072, 262144, 524288, 1048576)


def frontier_rows(models, concs, profiles, gpu_gib, headroom, steps=FRONTIER_STEPS):
    """权衡曲线数据版(供 GUI 复用): [(给b的ctx, 剩余给a的ctx, 备注), ...]"""
    if len(models) != 2:
        return []
    a, b = models
    pa, pb = profiles[a], profiles[b]
    out = []
    for ctx_b in steps:
        need_b = model_need(pb, ctx_b, concs.get(b, 8))[3]
        room_a = gpu_gib - headroom - need_b
        ctx_a = min(pa["native_context"], max_context(pa, room_a, concs.get(a, 8)))
        note = "✅" if ctx_a >= MIN_USEFUL_CTX else "⛔ 放不下"
        if ctx_a >= pa["native_context"]:
            note += f" ({a} 原生可达)"
        out.append((ctx_b, ctx_a, note))
    return out


def frontier(models, concs, profiles, gpu_gib, headroom):
    """两模型上下文权衡曲线: 固定一个的上下文, 求另一个的最大可行值"""
    rows = frontier_rows(models, concs, profiles, gpu_gib, headroom)
    if not rows:
        return
    a, b = models
    print(f"\n{'─' * 74}")
    print(f"权衡前沿 (余量 {headroom:.0f}GiB, 卡 {gpu_gib:.1f}GiB): {a} 与 {b} 的上下文兑换率")
    print(f"{'─' * 74}")
    print(f"  {'给'+b+'的上下文':>14} | {'剩余给'+a+'的最大上下文':>22} | 说明")
    for ctx_b, ctx_a, note in rows:
        print(f"  {ctx_b:>14,} | {ctx_a:>22,} | {note}")


def main():
    ap = argparse.ArgumentParser(description="llm-ctl 智能容量规划器")
    ap.add_argument("--gpu", default="pro6000", choices=list(GPUS))
    ap.add_argument("--headroom", type=float, default=6.0, help="预留显存余量 GiB (默认6)")
    ap.add_argument("--models", default="qwen4,cascade3")
    ap.add_argument("--qwen4-conc", type=int, default=13)
    ap.add_argument("--cascade3-conc", type=int, default=16)
    ap.add_argument("--frontier", action="store_true", help="只输出权衡曲线")
    ap.add_argument("--dump-profiles", action="store_true")
    args = ap.parse_args()

    profiles = load_profiles()
    if args.dump_profiles:
        path = os.path.expanduser("~/.config/llm-ctl/profiles.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(profiles, f, ensure_ascii=False, indent=2)
        print(f"档案已导出: {path}")
        return

    gpu_name, gpu_gib = GPUS[args.gpu]
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    unknown = [m for m in models if m not in profiles]
    if unknown:
        print(f"未知模型: {unknown} (内置: {list(profiles)})"); sys.exit(1)
    concs = {"qwen4": args.qwen4_conc, "cascade3": args.cascade3_conc}
    concs.update({m: 8 for m in models if m not in concs})

    unverified = [m for m in models if not profiles[m]["verified"]]
    print(f"\nGPU: {gpu_name} ({gpu_gib:.1f} GiB)   预留余量: {args.headroom:.0f} GiB   可用预算: {gpu_gib - args.headroom:.1f} GiB")
    if unverified:
        print(f"⚠️ 估算档案(误差±10-15%): {', '.join(unverified)} — 启动后用日志校正")

    if args.frontier:
        frontier(models, concs, profiles, gpu_gib, args.headroom)
        return

    # 方案A: 全部原生(用户的原始诉求)
    pa = allocate(models, protect=set(models), concs=concs, profiles=profiles,
                  gpu_gib=gpu_gib, headroom=args.headroom)
    print_plan("方案A · 全原生", "所有模型保证原生最长上下文", pa, gpu_name)

    if len(models) >= 2:
        # 方案B: 第一个模型原生优先, 其余挤压
        pb = allocate(models, protect={models[0]}, concs=concs, profiles=profiles,
                      gpu_gib=gpu_gib, headroom=args.headroom)
        print_plan("方案B · 主力原生", f"{models[0]} 保原生, 其余按剩余预算自动最大化", pb, gpu_name)
        # 方案C: 对称
        pc = allocate(models, protect={models[1]}, concs=concs, profiles=profiles,
                      gpu_gib=gpu_gib, headroom=args.headroom)
        print_plan("方案C · 对称优先", f"{models[1]} 保原生, 其余自动最大化", pc, gpu_name)
        frontier(models, concs, profiles, gpu_gib, args.headroom)

        # 建议
        print(f"\n{'─' * 74}")
        if not pa["feasible"]:
            print("建议: 双原生物理不可行(见方案A缺口)。在 B/C/前沿曲线中按需求选点:")
            print("  · 常用 Pi/Agent 长会话、喂大代码库 → 偏方案B(qwen4 原生 1M)")
            print("  · 常用代码/数学且需要长上下文 → 偏方案C或前沿曲线中后段")
            print("  · 折中点直接在前沿表里挑一行, 把两个 ctx 抄进配置")
        else:
            print("建议: 方案A可行, 直接采用。")
    else:
        m = models[0]
        room = gpu_gib - args.headroom
        print(f"\n单模型最大上下文(余量{args.headroom:.0f}GiB): "
              f"{max_context(profiles[m], room, concs[m]):,} tokens (原生 {profiles[m]['native_context']:,})")

    print(f"\n{'─' * 74}")
    print("用法: 把方案行里的 mem_fraction / flags 抄进 ~/.config/llm-ctl/config.json 对应卡片;")
    print("      启动后核对日志实际值(max_total_num_tokens / GPU KV cache size), 偏差>10% 校正档案。")


if __name__ == "__main__":
    main()
