from storage_paths import STORAGE_ROOT
import subprocess,time
for _ in range(600):
 for line in subprocess.check_output(['ps','-eo','uid=,comm=,args='],text=True).splitlines():
  parts=line.split(None,2)
  if len(parts)==3 and parts[1] in ('litellm','python','python3','python3.13') and '/app/config.yaml' in parts[2] and 'litellm' in parts[2] and '11434' in parts[2]:
   print(parts[0],parts[1],flush=True)
   subprocess.run(['setfacl','-m','u:'+parts[0]+':r',str(STORAGE_ROOT / "SGLang/litellm_config.yaml")],check=True)
   exit()
 time.sleep(.15)
