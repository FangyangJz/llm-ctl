import asyncio as a,json,time,random,sys,statistics as st,httpx
from pathlib import Path
clock=time.perf_counter
names=['qwen4-35b-a3b','cascade-3']
ports=[30001,30002]
async def stage(n,length,out,seed):
    label=f'{n}x{length}-{out}-{seed}'
    print('start',label,flush=True)
    payloads=[(i,dict(model=names[i],prompt=random.Random(seed*100+j*2+i).choices(range(1000,9000),k=length),max_tokens=out,stream=True,stream_options=dict(include_usage=True),ignore_eos=True,temperature=0)) for j in range(n) for i in range(2)]
    payloads=[(i,json.dumps(p).encode()) for i,p in payloads]
    samples=[]; metrics=[]; rows=[]
    proc=await a.create_subprocess_exec('nvidia-smi','-i','0','--query-gpu=memory.used,memory.free,utilization.gpu','--format=csv,noheader,nounits','-lms','100',stdout=a.subprocess.PIPE)
    start=clock()
    async def monitor():
        while line:=await proc.stdout.readline():
            used,free,gpu=map(int,line.decode().split(','))
            samples.append([clock()-start,used,free,gpu])
            if free<2048: raise RuntimeError('low memory')
    async def poll(i):
        while True:
            r=await client.get(f'http://127.0.0.1:{ports[i]}/metrics')
            r.raise_for_status()
            keys=('num_running_reqs','num_queue_reqs','full_token_usage','mamba_usage','num_retracted_reqs','num_requests_running','num_requests_waiting','kv_cache_usage_perc','num_preemptions_total')
            d={s.split('{')[0].split(':')[-1]:float(s.split()[-1]) for s in r.text.splitlines() if s.split('{')[0].split(':')[-1] in keys}
            metrics.append([clock()-start,i,d])
            await a.sleep(.5)
    async def send(i,body):
        first=last=usage=None; chunks=[]
        t=clock()
        async with client.stream('POST',f'http://127.0.0.1:{ports[i]}/v1/completions',headers={'Content-Type':'application/json'},content=body) as r:
            if r.status_code!=200:raise RuntimeError((i,r.status_code,(await r.aread())[:220]))
            async for line in r.aiter_lines():
                if not line.startswith('data:') or line.endswith('[DONE]'):continue
                p=json.loads(line[5:])
                if p.get('error'):raise RuntimeError(str(p['error'])[:200])
                if p.get("choices") and p["choices"][0].get("text"):
                    chunks.append(round(clock()-start,5))
                    last=clock()
                    first=first or last
                usage=p.get('usage') or usage
        assert usage and usage['completion_tokens']==out and usage['prompt_tokens']==length,usage
        rows.append(dict(i=i,chunks=chunks,ttft=first-t,rate=(out-1)/(last-first),start=t-start,first=first-start,last=last-start,end=clock()-start,usage=usage))
    async with httpx.AsyncClient(timeout=420,trust_env=False) as client:
        watchers=[a.create_task(monitor()),a.create_task(poll(0)),a.create_task(poll(1))]
        try:
            await a.sleep(1)
            jobs=a.gather(*(send(*p) for p in payloads))
            done,_=await a.wait([jobs,*watchers],return_when=a.FIRST_COMPLETED)
            for task in done:task.result()
            await a.sleep(.6)
        finally:
            proc.terminate()
            for w in watchers:w.cancel()
            await proc.wait()
            Path(label+'.json').write_text(json.dumps(dict(samples=samples,metrics=metrics,rows=rows)))
    print('peak/minfree',max(s[1] for s in samples),min(s[2] for s in samples),flush=True)
    for i in range(2):
        data=[r for r in rows if r['i']==i]
        print(names[i], 'ttft median/max, rate median, end-to-end aggregate',*[round(x,2) for x in [st.median(r['ttft'] for r in data),max(r['ttft'] for r in data),st.median(r['rate'] for r in data),out*n/(max(r['end'] for r in data)-min(r['start'] for r in data))]],{k:max(d[k] for _,j,d in metrics if j==i and k in d) for k in next(d for _,j,d in metrics if j==i) if any(j==i and k in d for _,j,d in metrics)},flush=True)
for spec in sys.argv[1:]:
    a.run(stage(*map(int,spec.split(','))))
