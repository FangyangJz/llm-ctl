import httpx,random,time,json,string
from pathlib import Path
model='qwen4-35b-a3b'
client=httpx.Client(trust_env=False,timeout=300)
end='\nIgnore the filler above. Write the integers from 1 to 10000 in order, separated by commas. Do not abbreviate or skip any numbers. Begin now.'
def messages(s):return [{'role':'user','content':s+end}]
def count(s):
    r=client.post('http://127.0.0.1:30001/tokenize',json=dict(model=model,messages=messages(s)))
    r.raise_for_status()
    return r.json()['count']
target=1044480
size=target-count(' a')+1
s=''.join(' '+x for x in random.Random(2978).choices(string.ascii_lowercase,k=size))
n=count(s)
if n!=target:
    s=s[:2*(size+target-n)]
    assert count(s)==target,n
print('input',target,flush=True)
start=time.monotonic()
first=usage=ctl=finish=None
done=False
with client.stream('POST','http://127.0.0.1:8765/api/chat',headers={'X-Ctl':'1'},json=dict(service='gateway',model=model,messages=messages(s),temperature=0,top_p=1,max_tokens=4096)) as r:
    print('HTTP',r.status_code,flush=True)
    r.raise_for_status()
    for line in r.iter_lines():
        if not line.startswith('data:'):continue
        if line[5:].strip()=='[DONE]':
            done=True
            break
        p=json.loads(line[5:])
        if p.get('error'): raise RuntimeError(str(p['error'])[:250])
        usage=p.get('usage') or usage
        ctl=p.get('ctl') or ctl
        for c in p.get('choices',[]):
            finish=c.get('finish_reason') or finish
            if first is None and any((c.get('delta') or {}).get(k) for k in ['content','reasoning','reasoning_content']):
                first=time.monotonic()-start
                print('first',first,flush=True)
result=dict(status=r.status_code,done=done,first=first,seconds=time.monotonic()-start,usage=usage,finish=finish,ctl=ctl)
print(result)
Path(__file__).with_name('result.json').write_text(json.dumps(result,indent=2))
assert done and ctl['state']=='ok' and usage['total_tokens']==1048576
