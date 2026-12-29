from pathlib import Path
import json,statistics as st
lines=['# Qwen4 1M 与 Cascade-3 8 路 64K 同卡网关压测','',
'SGLang 静态比例 0.56，vLLM 显存比例 0.31。Qwen4 从 Web /api/chat 选择 gateway，Cascade-3 请求 LiteLLM /v1/chat/completions，全部使用流式传输，超时 300 秒。每轮使用独立随机字母填充的文本，由模型分词器预先校验长度，温度 0。Qwen4 输入 1,044,480，输出 4,096。Cascade-3 每路输入 61,440，输出 4,096。两边同时提交，Cascade-3 每完成一路就补一路，直到 Qwen4 结束，再等在途请求全部完成。','']
for f in sorted(Path('.').glob('run*.json')):
    d=json.loads(f.read_text())
    rows=d['rows']
    if not any(r['i']==0 for r in rows):continue
    q,=[r for r in rows if not r['i']]
    c=[r for r in rows if r['i']]
    assert len(c)>=8 and all(r['usage']['total_tokens']==[1048576,65536][r['i']] and r['usage']['completion_tokens']==4096 for r in rows)
    a,b=q['first'],q['last']
    def peak(k):
        return max(m[k] for t,i,m in d['metrics'] if k in m)
    def calc(a,b):
        return sum(sum(a<=t<b for t in r['chunks'])*4096/len(r['chunks']) for r in c)/(b-a)
    full=[m['num_requests_running'] for t,i,m in d['metrics'] if i==1 and a<t<b]
    gpu=[g for t,u,fr,g in d['samples'] if a<t<b]
    free=min(fr for t,u,fr,g in d['samples'])
    used=max(u for t,u,fr,g in d['samples'])
    print(f.name,'chunks',sorted(set(len(r['chunks']) for r in rows)),'free',free,'used',used)
    lines.extend([f'## {f.stem}','',
        f'- 完成 Qwen4 1 条、Cascade-3 {len(c)} 条。整轮耗时 {max(r["end"] for r in rows)-q["start"]:.1f} 秒，含尾部请求。',
        f'- 主卡峰值 {used/1024:.3f} GiB，最少空闲 {free/1024:.3f} GiB。Qwen4 生成期间平均 GPU 利用率 {st.mean(gpu):.1f}%。',
        f'- Qwen4 首段等待 {q["ttft"]:.2f} 秒，生成 {b-a:.2f} 秒，生成速度 {q["rate"]:.2f} Token/s，含预填充 {4096/(q["end"]-q["start"]):.2f} Token/s。',
        f'- Qwen4 生成期间，Cascade-3 合计 {calc(a,b):.2f} Token/s，按 8 路分摊 {calc(a,b)/8:.2f} Token/s。vLLM 运行数为 8 的采样占比 {full.count(8)/len(full):.1%}，最少 {min(full):g} 路。',
        f'- Qwen4 预填充期间，Cascade-3 合计 {calc(q["start"],a):.2f} Token/s。Cascade-3 全轮单请求生成速度中位数 {st.median(r["rate"] for r in c):.2f} Token/s，首段等待中位数 {st.median(r["ttft"] for r in c):.2f} 秒。',
        f'- 缓存峰值 Qwen4 {peak("full_token_usage"):.1%}，Cascade-3 {peak("kv_cache_usage_perc"):.1%}。SGLang 回撤计数峰值 {peak("num_retracted_reqs"):g}，vLLM 抢占计数峰值 {peak("num_preemptions_total"):g}。',''])
    assert all(r['done'] and r['status']==200 for r in rows)
    gap=max(max(y-x for x,y in zip(r['chunks'],r['chunks'][1:])) for r in rows)
    cq=max(r['end']-r['start'] for r in c)
    lines.extend([f'全部 HTTP 200，均收到 [DONE]。Qwen4 完整耗时 {q["end"]-q["start"]:.2f} 秒，Cascade-3 最长单请求 {cq:.2f} 秒，最长首段等待 {max(r["ttft"] for r in c):.2f} 秒。首段后所有请求相邻非空文本块的最大间隔为 {gap:.2f} 秒。',''])
    active=[r for r in c if r['first']<b and r['last']>a]
    windows=[]
    for r in active:
        at=max(a,r['first'])
        group=[v for v in active if v['first']<=at<v['last']]
        if len(group)==8:
            windows.append((min(b,min(v['last'] for v in group))-at,group))
    if not windows:continue
    last=max(windows,key=lambda w:w[0])[1]
    l=max(a,max(r["first"] for r in last))+1
    h=min(b,min(r["last"] for r in last))-1
    if h>l:
        qr=sum(l<=t<h for t in q["chunks"])*4096/len(q["chunks"])/(h-l)
        lines.extend([f'最长连续 8 路与 Qwen4 共同生成，扣除两端各 1 秒，窗口 {h-l:.1f} 秒。Qwen4 {qr:.1f} Token/s，Cascade-3 合计 {calc(l,h):.1f} Token/s，平均每路 {calc(l,h)/8:.1f} Token/s。',''])
lines+=['## 统计口径','',
'按 usage 校验输入、输出。单请求生成速度为 4095 除以首末非空文本块间隔。并发合计按重叠时段内各流文本块占其总块数的比例分摊实际输出 Token，包含换批和预填充等待。首段时间从发起请求算起。主卡显存每 100 ms 采样，可能遗漏短时尖峰。引擎指标约每 0.5 秒采样。合成负载用于测容量和速度，不衡量回答质量。未刻意触发超时，未测试真实业务流量或长时间稳定性。']
Path('report.md').write_text('\n'.join(lines)+'\n')
