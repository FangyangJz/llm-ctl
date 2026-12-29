from pathlib import Path
import json,statistics as st
lines=['# Qwen4 与 Cascade-3 同卡并发测试','',
'SGLang Qwen4 静态显存比例 0.56，vLLM Cascade-3 显存比例 0.31、最大并发 8、最大长度 65536。分别直连本机 30001、30002 的 /v1/completions，同时发起等量请求。使用不同种子的随机 Token ID，固定输出长度，按 usage 核实。测试请求计入引擎累计。','',
'|每模型并发|每路输入 + 输出|模型|首段延迟中位 / 最大 (s)|单路生成中位 (tok/s)|端到端合计 (tok/s)|缓存峰值|整卡峰值 / 最小空闲 (GiB)|',
'|---:|---:|---|---:|---:|---:|---:|---:|']
specs=[]
for f in sorted(Path('.').glob('*x*-*-*.json'),key=lambda p:int(p.stem.split('-')[-1])):
    spec=f.stem.replace('x',',').replace('-',',')
    n,l,o,seed=map(int,spec.split(','))
    d=json.loads(f.read_text())
    assert len(d['rows'])==2*n
    specs.append(spec)
    for i,name in enumerate(['Qwen4','Cascade-3']):
        rr=[r for r in d['rows'] if r['i']==i]
        assert len(rr)==n and all(r['usage']['completion_tokens']==o and r['usage']['prompt_tokens']==l for r in rr)
        tt=[r['ttft'] for r in rr]
        cache=max(m[['full_token_usage','kv_cache_usage_perc'][i]] for _,j,m in d['metrics'] if j==i)
        peak=max(s[1] for s in d['samples'])/1024
        free=min(s[2] for s in d['samples'])/1024
        speed=n*o/(max(r['end'] for r in rr)-min(r['start'] for r in rr))
        lines.append(f"|{n}|{l} + {o}|{name}|{st.median(tt):.2f} / {max(tt):.2f}|{st.median(r['rate'] for r in rr):.1f}|{speed:.1f}|{cache:.1%}|{peak:.2f} / {free:.2f}|")
lines+=['','单路生成速度按 (输出 Token 数 − 1) / 首末非空文本块时间差近似，包含其他请求预填充引起的等待。端到端合计按该模型全部输出 Token 除以从发起到该模型最后一路结束的总时间，含预填充。每档单次测试，调度和流式分块会造成波动。','',
'整卡用 nvidia-smi 每 100 ms 采样，短暂尖峰可能漏采。缓存为约 0.5 秒采样的 SGLang full_token_usage 和 vLLM kv_cache_usage_perc，不能直接换算为整卡显存占用。','',
'在本目录中使用项目 Web 虚拟环境执行以下命令可复测。复测会覆盖同种子文件，需保证引擎空闲。','','    python stress.py '+' '.join(specs),'    python summarize.py']
Path('report.md').write_text('\n'.join(lines)+'\n')
if all(len(r.get("chunks",[]))==o for r in d['rows']):
    lo=max(r["first"] for r in d["rows"])+1
    hi=min(r["last"] for r in d["rows"])-1
    if hi>lo:
        lines += ['',f'最后一档全部请求共同生成的窗口（两端各去掉 1 秒）长 {hi-lo:.2f} 秒。该档每路非空文本块数与实际输出 Token 数均一致，按窗口内块数估算持续生成吞吐。']
        for i,name in enumerate(['Qwen4','Cascade-3']):
            rate=sum(lo<t<hi for r in d['rows'] if r['i']==i for t in r["chunks"])/(hi-lo)
            lines.append(f'- {name} 合计 {rate:.1f} Token/s，平均每路 {rate/n:.1f} Token/s。')
Path('report.md').write_text('\n'.join(lines)+'\n')
