import asyncio as a,json,time,random,sys,statistics as st,httpx
from pathlib import Path
clock=time.perf_counter
names=['qwen4-35b-a3b','cascade-3']
ports=[30001,30002]
async def stage(seed):
    label=f'run{seed}'
    out=4096
    def body(i,j):
        length=[1048576,65536][i]-out
        end="\nIgnore the filler above. Write the integers from 1 to 10000 in order, separated by commas. Do not abbreviate or skip any numbers. Begin now."
        def payload(s):
            return dict(model=names[i],messages=[dict(role="user",content=s+end)])
        def count(s):
            r=httpx.post(f"http://127.0.0.1:{ports[i]}/tokenize",json=payload(s),timeout=60,trust_env=False)
            r.raise_for_status()
            return r.json()["count"]
        size=length-count(" a")+1
        s="".join(" "+x for x in random.Random(seed*100000+j*2+i).choices("abcdefghijklmnopqrstuvwxyz",k=size))
        assert count(s)==length
        p=dict(**payload(s),max_tokens=out,temperature=0,top_p=1)
        if i:p.update(stream=True,stream_options=dict(include_usage=True),extra_body=dict(ignore_eos=True))
        else:p.update(service="gateway")
        return json.dumps(p).encode()
    initial=[body(0,0)]+[body(1,j) for j in range(24)]
    finished=a.Event()
    print('starting',label,flush=True)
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
        length=[1048576,65536][i]-out
        first=last=usage=None; chunks=[]
        t=clock(); done=False; ctl=None
        async with client.stream('POST',['http://127.0.0.1:8765/api/chat','http://127.0.0.1:11434/v1/chat/completions'][i],headers={'Content-Type':'application/json','X-Ctl':'1'},content=body) as r:
            if r.status_code!=200:raise RuntimeError((i,r.status_code,(await r.aread())[:220]))
            async for line in r.aiter_lines():
                if line.endswith('[DONE]'):done=True;break
                if not line.startswith('data:'):continue
                p=json.loads(line[5:])
                if p.get('error'):raise RuntimeError(str(p['error'])[:200])
                ctl=p.get("ctl") or ctl
                if p.get("choices") and any(p["choices"][0].get("delta",{}).get(k) for k in ("content","reasoning","reasoning_content","tool_calls")):
                    chunks.append(round(clock()-start,5))
                    last=clock()
                    if not first:print(names[i],"first",round(last-start,2),flush=True)
                    first=first or last
                usage=p.get('usage') or usage
        assert done and (i or ctl['state']=='ok')
        assert usage and usage['completion_tokens']==out and usage['prompt_tokens']==length,usage
        rows.append(dict(i=i,done=done,ctl=ctl,status=r.status_code,chunks=chunks,ttft=first-t,rate=(out-1)/(last-first),start=t-start,first=first-start,last=last-start,end=clock()-start,usage=usage))
        print(names[i],"done",round(clock()-start,2),usage['total_tokens'],flush=True)
    async def qwen():
        await send(0,initial[0])
        finished.set()
    async def cascade(j):
        data=initial[j+1]
        while not finished.is_set():
            await send(1,data)
            if finished.is_set():break
            j+=8
            data=initial[j+1] if j<24 else await a.to_thread(body,1,j)
    async with httpx.AsyncClient(timeout=300,trust_env=False) as client:
        watchers=[a.create_task(monitor()),a.create_task(poll(0)),a.create_task(poll(1))]
        try:
            await a.sleep(1)
            jobs=a.gather(qwen(),*(cascade(j) for j in range(8)))
            done,_=await a.wait([jobs,*watchers],return_when=a.FIRST_COMPLETED)
            for task in done:task.result()
            await a.sleep(.6)
        finally:
            proc.terminate()
            for w in watchers:w.cancel()
            await proc.wait()
            Path(label+'.json').write_text(json.dumps(dict(samples=samples,metrics=metrics,rows=rows)))
    print('peak/minfree',max(s[1] for s in samples),min(s[2] for s in samples),flush=True)
for spec in sys.argv[1:]:
    a.run(stage(int(spec)))
