# llm-ctl —— 双引擎 LLM 服务桌面控制台

默认桌面入口为 **llm-ctl Studio**，使用 GTK 3 和 WebKitGTK 4.1 显示 Web v1.3 界面。AppImage 内置前端和 Python 后端。应用菜单中搜索「LLM 服务控制台」。

打开时复用本机 8765 端口已运行的控制台，关窗不会停止独立运行的 Web 服务。无服务时自动启动包内后端，随窗口退出，因此此模式下下载会暂停，进行中的请求可能被中断。两种模式都不在退出时停止模型容器。桌面日志位于 `~/.local/state/llm-ctl/desktop.log`。

[Web 版配置及功能](#web-控制台-v13) 也适用于新版 AppImage。原 Tkinter 入口 `python3 llm_ctl.py` 保留，下文旧版窗口相关说明仅适用于该入口。

在一台工作站上管理 **SGLang / vLLM 双引擎**的多个 LLM 容器服务，外加 **LiteLLM 统一网关**，一键启停、显存监控、日志查看、聊天测试、网关配置生成。

部署示例：在同一台工作站运行 SGLang 与 vLLM，通过 LiteLLM 提供统一入口。

示例存储根目录为 `/srv/llm-ctl`。如需自定义，将绝对路径写入 `~/.config/llm-ctl/storage-root`，显式配置的路径优先。

[Pi Agent 通过 Tailscale 接入 LiteLLM 的配置和排错指南](doc/pi-litellm.md)

## 经典 Tkinter 版功能特性

- **双引擎支持**：SGLang 与 vLLM 服务卡片统一管理，引擎徽章区分，Notebook 三页签（SGLang / vLLM / 统一网关）
- **模型卡片**：启停 / 重启 / 删除 / 实时日志 / 查看完整 docker 命令 / 逐字段设置面板
- **GPU 状态条**：显存占用实时刷新
- **"+ 添加新模型卡片"**：图形化添加新服务（HF 模型 ID、端口、显存参数、引擎选择）
- **LiteLLM 网关**：一键生成 `litellm_config.yaml` 并起网关容器，OpenAI 兼容统一入口
- **聊天测试**：内置聊天窗口（Ctrl+Enter 发送），推理模型的 `reasoning_content` 灰色分隔显示
- **Docker 权限引导**：无 docker 组权限时显示黄色警告条 + 「授权 Docker…」按钮（`sg docker` + sudo 密码兜底）
- **操作日志**：`~/.config/llm-ctl/app.log`，每次点击/命令/报错全记录（排查"点了没反应"的关键）

## 架构总览

```
LAN Agent / pi / 任何 OpenAI 客户端
        │
        ▼
  LiteLLM 网关 :11434  (ghcr.io/berriai/litellm:main-latest)
        │ 按 model_name 路由
        ├──────────────────────────────┐
        ▼                              ▼
  SGLang :30001                   vLLM :30002
  qwen4-35b-a3b                   cascade-3
  (lmsysorg/sglang:latest)        (vllm/vllm-openai:latest)
        │                              │
        ▼                              ▼
  /srv/llm-ctl/SGLang              /srv/llm-ctl/vLLM
  (HF 权重缓存挂载)             (HF 权重缓存挂载)
```

## 文件清单

| 路径 | 说明 |
|---|---|
| `~/llm-ctl/llm_ctl.py` | 主程序源码（约 43KB，纯标准库，无第三方运行时依赖） |
| `~/llm-ctl/build.sh` | 一键打包 AppImage 脚本 |
| `~/llm-ctl/llm-ctl.spec` | PyInstaller 配置（build.sh 自动生成/使用） |
| `~/llm-ctl/build/appimagetool-x86_64.AppImage` | 打包工具（不入 git；缺失时 build.sh 自动下载） |
| `~/Applications/llm-ctl-x86_64.AppImage` | **成品**（约 33 MiB，Studio 窗口、静态资源和 Python 后端） |
| `~/.local/share/applications/llm-ctl.desktop` | 应用菜单入口 |
| `~/.local/share/icons/hicolor/scalable/apps/llm-ctl.svg` | 应用图标 |
| `~/.config/llm-ctl/config.json` | **服务定义**（所有模型卡片参数） |
| `~/.config/llm-ctl/app.log` | 操作日志 |

## 部署到新电脑

### 目标机器要求

| 项 | 要求 |
|---|---|
| 系统 | Linux x86_64，需 GTK 3、WebKitGTK 4.1、curl、setsid 及兼容 glibc |
| GPU | NVIDIA 卡（显存按模型定；96GB 可同卡双开 30B 级） |
| 驱动 | NVIDIA 驱动 + **nvidia-container-toolkit** 装好（`nvidia-smi` 和 `docker run --gpus all` 能通） |
| Docker | 已安装；当前用户加入 docker 组：`sudo usermod -aG docker $USER`（**加组后必须注销重登**） |
| Python | **仅构建时需要**（AppImage 成品自包含，目标机不用装） |

### 方式 A：直接拷贝成品（推荐）

```bash
# 1. 拷 AppImage（放哪都行，记住路径）
scp 旧机:~/Applications/llm-ctl-x86_64.AppImage ~/Applications/
chmod +x ~/Applications/llm-ctl-x86_64.AppImage

# 2. 拷图标和桌面入口
scp 旧机:~/.local/share/icons/hicolor/scalable/apps/llm-ctl.svg \
    ~/.local/share/icons/hicolor/scalable/apps/
scp 旧机:~/.local/share/applications/llm-ctl.desktop \
    ~/.local/share/applications/
#    ⚠️ 编辑 .desktop 里两处绝对路径: Exec= 的 AppImage 路径、以及如有 Icon 绝对路径
update-desktop-database ~/.local/share/applications 2>/dev/null

# 3. 拷配置(可选,含全部服务定义;权重目录路径不一致时需改 cache_dir 字段)
scp 旧机:~/.config/llm-ctl/config.json ~/.config/llm-ctl/
```

**libfuse 注意**：Ubuntu 24.04+/26.04 只有 libfuse3，双击 AppImage 会报
`dlopen(): error loading libfuse.so.2`。两种解法：

```bash
sudo apt install libfuse2t64          # 解法1: 装 fuse2,之后可正常双击
# 或解法2: 环境变量方式运行(桌面入口已内置此变量,终端手动跑时):
APPIMAGE_EXTRACT_AND_RUN=1 ~/Applications/llm-ctl-x86_64.AppImage
```

### 方式 B：从源码构建

构建需要 Node.js 22.12+、npm、Python 3.10+（含 venv 和 tkinter）、C 编译器和 WebKitGTK 4.1 开发文件。当前 Ubuntu 环境中也可由构建脚本使用 apt download 将头文件解包到 build/gtk-dev，无需系统级安装。

```bash
cd ~/llm-ctl
./build.sh                  # 生成 dist/llm-ctl-x86_64.AppImage
./desktop/install.sh        # 备份旧包与菜单，安装到 ~/Applications
```

备份在 `~/Applications/llm-ctl-backups/<时间戳>/`。若要回退，关闭窗口，将备份中的 AppImage 复制回 `~/Applications/`，将 llm-ctl.desktop 复制回 `~/.local/share/applications/`。另行打包经典版用 `./desktop/build-tk.sh`，产物名为 llm-ctl-tk-x86_64.AppImage。

### 整机迁移加分项（可选但省很多事）

```bash
# 权重直接 rsync,新机器零下载(注意目录大,20~40GB/模型):
rsync -a 旧机:/srv/llm-ctl/SGLang/ 新机:/srv/llm-ctl/SGLang/
rsync -a 旧机:/srv/llm-ctl/vLLM/  新机:/srv/llm-ctl/vLLM/
# Docker 镜像也可搬运(比重拉快,尤其国内网络):
docker save lmsysorg/sglang:latest | gzip > sglang.img.gz   # 新机器: docker load < sglang.img.gz
```

## 首次使用

1. **Docker 权限**：已入 docker 组则无感；否则 app 顶部出现黄色警告条，点「授权 Docker…」输入 sudo 密码（内部走 `sg docker -c "docker ..." </dev/null`，非交互可用）。
2. **添加模型卡片**：点「+ 添加新模型卡片」，填 HF 模型 ID / 端口 / 显存参数 / 选引擎。或直接编辑 `~/.config/llm-ctl/config.json`（字段表见下）。
3. **国内网络加速**（重要）：
   - Docker Hub 直连可能 0 MB/s：先拉镜像站再改回标准名：
     ```bash
     docker pull docker.m.daocloud.io/vllm/vllm-openai:latest
     docker tag docker.m.daocloud.io/vllm/vllm-openai:latest vllm/vllm-openai:latest
     ```
   - HF 权重下载：app 生成的容器命令**自动注入** `HF_ENDPOINT=https://hf-mirror.com`；大文件下载务必带 `HF_HUB_DISABLE_XET=1`（Xet 协议在容器内无代理会卡死），写进卡片的 `env` 字段。
4. **权重目录约定**：每张卡片的 `cache_dir` 挂载为容器内 `/root/.cache/huggingface`。建议按引擎分目录互不污染：SGLang → `/srv/llm-ctl/SGLang`，vLLM → `/srv/llm-ctl/vLLM`。
5. **同卡多模型显存分配**：`mem_fraction`（SGLang）/ `gpu-memory-utilization`（vLLM）是**占整卡显存的比例**，同卡多开时总和留 ~10% 余量。请根据当前负载实测剩余显存。

## config.json 字段参考

```jsonc
{
  "id": "coder",                    // 唯一标识
  "kind": "vllm",                   // sglang | vllm | gateway
  "name": "Cascade-3 代码/数学模型", // 卡片显示名
  "container": "vllm-cascade",      // docker 容器名
  "image": "vllm/vllm-openai:latest",
  "port": 30002,                    // 宿主端口(映射到容器同端口)
  "model_path": "Xylolabs/Nemotron-Labs-Cascade-3-30B-A3B-NVFP4",  // HF ID 或本地路径
  "served_model_name": "cascade-3", // API 里的模型名
  "mem_fraction": "0.40",           // SGLang=--mem-fraction-static, vLLM=--gpu-memory-utilization
  "tp": "1",                        // 张量并行数
  "kv_cache_dtype": "",             // SGLang 专用;vLLM/Mamba 混合架构留空
  "gpus": "",                       // 空=全部卡; 或 "0" / "0,1"
  "extra_args": "...",              // 引擎附加参数(shlex 规则,见踩坑备忘)
  "env": "HF_HUB_DISABLE_XET=1 VLLM_USE_DEEP_GEMM=0",  // 容器环境变量(空格分隔)
  "entrypoint": "",                 // ⚠️ vLLM 镜像自带 ENTRYPOINT ["vllm","serve"],必须留空!
                                   //    SGLang 留空时代码自动注入 "sglang serve"
  "shm": "32g",                     // 共享内存(Mamba/大模型建议 32g)
  "cache_dir": "/srv/llm-ctl/vLLM"      // HF 权重缓存宿主目录
}
```

gateway 类型卡片额外字段：`config_path`（litellm_config.yaml 路径，默认 `/srv/llm-ctl/SGLang/litellm_config.yaml`）。

## 已验证的模板配置（照抄可用）

以下为三张示例卡片，按实际环境调整后放进 `config.json`：

```json
{
  "services": [
    {
      "id": "qwen4", "kind": "sglang", "name": "Qwen4 主力模型",
      "container": "sglang-qwen4", "image": "lmsysorg/sglang:latest",
      "port": 30001, "model_path": "nvidia/Qwen4-35B-A3B-NVFP4",
      "served_model_name": "qwen4-35b-a3b", "mem_fraction": "0.56", "tp": "1",
      "kv_cache_dtype": "fp8_e4m3", "gpus": "",
      "extra_args": "--trust-remote-code --reasoning-parser qwen4 --tool-call-parser qwen4 --chunked-prefill-size 4096"
    },
    {
      "id": "coder", "kind": "vllm", "name": "Cascade-3 代码/数学模型",
      "container": "vllm-cascade", "image": "vllm/vllm-openai:latest",
      "port": 30002, "model_path": "Xylolabs/Nemotron-Labs-Cascade-3-30B-A3B-NVFP4",
      "served_model_name": "cascade-3", "mem_fraction": "0.40", "tp": "1",
      "kv_cache_dtype": "", "gpus": "",
      "extra_args": "--quantization modelopt_fp4 --trust-remote-code --max-num-seqs 32 --enable-auto-tool-choice --tool-call-parser qwen3_coder --mamba-ssm-cache-dtype float32 --mamba-cache-mode align --default-chat-template-kwargs '{\"enable_thinking\":true,\"truncate_history_thinking\":false}' --reasoning-parser nano_v3 --reasoning-parser-plugin /root/.cache/huggingface/nano_v3_reasoning_parser.py",
      "env": "HF_HUB_DISABLE_XET=1 VLLM_USE_DEEP_GEMM=0",
      "entrypoint": "", "shm": "32g", "cache_dir": "/srv/llm-ctl/vLLM"
    },
    {
      "id": "gateway", "kind": "gateway", "name": "LiteLLM 统一网关",
      "container": "llm-gateway", "image": "ghcr.io/berriai/litellm:main-latest",
      "port": 11434, "config_path": "/srv/llm-ctl/SGLang/litellm_config.yaml"
    }
  ]
}
```

### Cascade-3 (Nemotron-H × NVFP4) 专项说明

- **必须用 vLLM，不要用 SGLang**：SGLang 1.0 对该组合有连环 bug（mamba 状态缓存配额、norm 内核 dtype、fp8 KV 不兼容……连崩 9 次已放弃）。vLLM ≥ 0.25.1 首启即成功。
- **工具调用**（pi/Agent 必带 `tool_choice:"auto"`）：官方配方 `--enable-auto-tool-choice --tool-call-parser qwen3_coder`，缺了会报 400。
- **推理分离**：`--reasoning-parser nano_v3` + 插件脚本。插件文件需先下载放进 vLLM 的 `cache_dir`：
  ```bash
  curl -L -o /srv/llm-ctl/vLLM/nano_v3_reasoning_parser.py \
    "https://hf-mirror.com/nvidia/Nemotron-Labs-Cascade-3-30B-A3B/resolve/main/scripts/nano_v3_reasoning_parser.py"
  # 容器内路径 = /root/.cache/huggingface/nano_v3_reasoning_parser.py
  ```
- **Mamba 官方口径**：`--mamba-ssm-cache-dtype float32 --mamba-cache-mode align`。
- **`--kv-cache-dtype` 留空**：Mamba 混合架构不适用 fp8 KV。
- **上下文别贪**：模型标称 1M，但 KV 池实际多大取决于显存配额；pi 等客户端的 contextWindow 按 KV 池设（当时 16.6GiB KV ≈ 26 万 token 稳妥）。

## 局域网访问

网关起好后，局域网任意 OpenAI 客户端：

```
base_url: http://<本机局域网IP>:11434/v1     # 例: http://192.0.2.10:11434/v1
api_key:  任意非空字符串(如 EMPTY)
model:    qwen4-35b-a3b / cascade-3
```

`litellm_config.yaml` 样例（app 的网关页签可自动生成）：

```yaml
model_list:
  - model_name: qwen4-35b-a3b
    litellm_params:
      model: openai/qwen4-35b-a3b
      api_base: http://127.0.0.1:30001/v1
      api_key: EMPTY
  - model_name: cascade-3
    litellm_params:
      model: openai/cascade-3
      api_base: http://127.0.0.1:30002/v1
      api_key: EMPTY
litellm_settings:
  request_timeout: 300
router_settings:
  timeout: 300
  stream_timeout: 300
general_settings:
  dangerously_permit_weak_or_unset_master_key: true
```

### 接入 pi（可选）

`~/.pi/agent/models.json` 的 provider 指向网关即可，例：

```jsonc
{ "sglang": { "baseUrl": "http://127.0.0.1:11434/v1", "apiKey": "EMPTY",
  "models": {
    "qwen4-35b-a3b": { "contextWindow": 1048576, "reasoning": true },
    "cascade-3":     { "contextWindow": 262144,  "reasoning": true }
  } } }
```

## 智能容量规划器（GUI + planner.py）

app 底部工具栏「**容量规划…**」打开规划面板：拖**显存余量滑块**实时重算每个模型的上下文/并发/fraction/显存预测，勾选=保原生上下文、不勾=自动挤压，底部显示双模型权衡前沿曲线，「**应用到配置**」一键写回服务卡片（重建容器后生效）。命令行版 `planner.py` 同源同逻辑：

```bash
cd ~/llm-ctl
python3 planner.py                     # 默认: PRO 6000 + qwen4 + cascade3, 余量 6GiB
python3 planner.py --headroom 8        # 多留余量(给其他任务用)
python3 planner.py --frontier          # 只看两模型上下文权衡曲线
python3 planner.py --qwen4-conc 20     # 指定并发(mamba 状态随并发增长)
python3 planner.py --dump-profiles     # 导出模型档案到 ~/.config/llm-ctl/profiles.json, 改完重跑即生效
```

- 档案数据：qwen4 = SGLang 日志实测（verified）；cascade = 估算（⚠️ 启动后用 `docker logs vllm-cascade | grep -i "KV cache size"` 校正 `kv_bytes_per_token`，误差 ±10-15%）
- 方案输出 `mem_fraction` + flags（SGLang：`--context-length/--max-running-requests/--max-mamba-cache-size`；vLLM：`--max-model-len/--max-num-seqs`）→ 抄进 config.json 对应卡片即可
- 启动后务必核对日志实际值（`max_total_num_tokens` / `GPU KV cache size`），偏差 >10% 校正档案再规划
- 原理与实测账本见 `doc/CAPACITY.md`

## 踩坑备忘（都是血泪，务必读）

| 症状 | 原因 | 解法 |
|---|---|---|
| 双击 AppImage 报 `libfuse.so.2` | 新系统只有 libfuse3 | `sudo apt install libfuse2t64` 或 `APPIMAGE_EXTRACT_AND_RUN=1` 运行 |
| 重新打包报 `sfs_mksquashfs error` | 旧实例还在运行占用文件 | 先 `pkill -f 'llm-ctl-x86_64'` |
| vLLM 容器起来变成 `vllm serve vllm serve` | 镜像自带 ENTRYPOINT，配置里又填了 | vLLM 卡片 `entrypoint` 字段**留空** |
| vLLM 收到 `{enable_thinking:true,...}` 非法 JSON | `extra_args` 里裸写 JSON，被 shlex 剥掉双引号 | JSON 参数必须**单引号包裹**：`'{"k":true}'` |
| 容器内下载大权重卡死 0% | HF Xet 协议无代理环境问题 | `env` 加 `HF_HUB_DISABLE_XET=1` |
| `docker pull` 0 MB/s | Docker Hub 直连被墙 | 走 `docker.m.daocloud.io` 镜像站再 `docker tag` 回标准名 |
| pi 报 400 `"auto" tool choice requires...` | vLLM 没开工具调用 | `--enable-auto-tool-choice --tool-call-parser qwen3_coder` |
| 容器起不来：`open /run/nvidia-persistenced/socket` | persistenced 死了（驱动升级会顺带杀它） | `sudo systemctl start nvidia-persistenced`（开机由 nvidia PCI 设备单元自动拉起） |
| `nvidia-smi` 报 Driver/library version mismatch | **升级驱动后没重启**，内核模块还是旧的 | `sudo reboot`（升级前确认 `dkms status` 新模块已构建） |
| SGLang 跑 Nemotron-H×NVFP4 连环崩 | SGLang 1.0 对该组合多个 bug | 转 vLLM（见上方专项说明） |
| 终端里 `sudo` 卡住等密码 | 脚本/工具非交互环境 | `sg docker -c "docker ..." </dev/null`（docker 组）或提前配 NOPASSWD |
| `usermod -aG docker` 后仍无权限 | 组变更需重新登录生效 | 注销重登（或重启） |
| 点「启动」没反应 | 看 `~/.config/llm-ctl/app.log` | 日志里有完整命令与报错（历史 bug 已修：stdin/input 冲突、pkill 自杀） |

## 故障排查

```bash
tail -f ~/.config/llm-ctl/app.log        # app 的每个操作与报错
docker logs -f vllm-cascade                 # 引擎容器日志(起不来先看这个)
docker logs -f llm-gateway                  # 网关日志
curl http://127.0.0.1:30002/v1/models       # 引擎直连健康检查
curl http://127.0.0.1:11434/v1/models       # 网关健康检查
nvidia-smi                                  # 显存分配是否符合预期
```

常见 400/500：网关报 `model group 'xxx' failed` → 先看对应引擎容器日志，再核对 `litellm_config.yaml` 的 `api_base` 端口。

## 卸载

```bash
rm ~/Applications/llm-ctl-x86_64.AppImage
rm ~/.local/share/applications/llm-ctl.desktop ~/.local/share/icons/hicolor/scalable/apps/llm-ctl.svg
docker rm -f sglang-qwen4 vllm-cascade llm-gateway        # 容器
rm -rf ~/.config/llm-ctl                                # 配置与日志(可选)
# 权重与镜像(可选,体积大): rm -rf /srv/llm-ctl/SGLang /srv/llm-ctl/vLLM; docker rmi lmsysorg/sglang:latest vllm/vllm-openai:latest
```

---


## Web 控制台 v1.3

以下为独立运行源码 Web 服务的步骤。使用已打包桌面版时无需另行启动。需要 Python 3.10+（含 venv 和 tkinter，后端导入原模块）、Node.js 22.12+ 和 npm。首次启动会安装依赖并构建 React 前端。

```bash
cd ~/llm-ctl
./web/start.sh
```

打开 http://127.0.0.1:8765 ，按 Ctrl+C 结束 Web 进程，容器继续运行。可设置环境变量 `LLM_WEB_PORT` 更换端口。只绑定回环地址，无登录系统，可读取模型环境变量和控制 Docker。仅在可信单用户机器使用，勿通过代理开放到公网。

- 首次启动从 `~/.config/llm-ctl/config.json` 和已有网关 YAML 复制到 `~/.config/llm-ctl/web/`。没有原配置时使用程序默认值。Web 副本独立保存，不会自动同步。可用 `LLM_WEB_HOME` 指定其他独立目录。聊天记录在该目录的 `chat.db`，以明文保存。
- 推理服务支持添加、编辑、移除卡片、查看命令和最近 200 行日志。全部启动和全部停止包含网关。两版管理相同 Docker 容器，移除 Web 卡片会保留容器。启动和重启沿用已有容器参数，重建会删除同名容器及可写层，再按 Web 副本创建。先核对命令和挂载路径。
- API 网关页面可重新生成 Web YAML。这会覆盖副本内的自定义项。原容器继续挂载旧文件，重建后挂载 Web 文件。默认 LiteLLM 配置允许无密钥访问，监听所有网卡。
- 聊天输入框按 Enter 发送，Shift+Enter 换行，也保留 Ctrl+Enter 发送。
- 聊天支持选择网关或直连端点，读取 /v1/models，也可填写别名。发送时带上当前会话的全部历史问答，系统提示和采样设置只在当前页面有效。模型须支持 OpenAI 兼容流式请求且无需鉴权。
- GPU 页面每 4 秒采样，保留最近 60 次。容量规划使用 planner.py 档案，仅计算选中的模型。应用参数后重建生效，请核对 GPU 绑定、实际显存和启动日志。
- 本机默认 Docker 套接字由 docker 组管理时，启动脚本会检查账号已有的组成员资格，必要时用 sg docker 启动 Web 进程。当前终端不允许切组时，可在项目根目录执行 `./web/start.sh --background` 通过 systemd 用户服务运行。关闭终端后服务继续运行，不设置开机自启。用 `systemctl --user status llm-ctl-web` 查看状态，`systemctl --user stop llm-ctl-web` 停止控制台。此方式不会改变其他终端的用户组，未加入 docker 组的账号不会自动获权。Web 页面不收集 sudo 密码。若 nvidia-smi 报驱动和库版本不一致，需先恢复主机 NVML 正常工作。

开发时执行 `cd web && npm ci && npm run build`，后端从项目根目录启动。完成首次安装后可在项目根目录运行 `web/.venv/bin/python -m unittest web.test_server web.test_catalog web.test_scheduler`，测试使用临时配置和模拟 Docker。

### 模型库和下载中心

1. 在「发现模型」选择 Hugging Face 或 ModelScope，搜索关键词或输入完整的组织名/仓库名。点击模型旁的链接核对来源和许可。预览显示文件、总大小和磁盘可用空间，确认后加入串行下载队列。
2. 在「下载中心」查看进度、暂停或继续。已下载分片和任务元数据保存在磁盘。重启后未完成任务转为暂停，手动继续。支持 HTTP Range 的服务器可从断点继续，否则重下当前文件。站点提供 SHA-256 时校验文件。
3. 「本地模型」扫描原服务的 Hugging Face 快照缓存、用户默认 Hugging Face 缓存及 Web 下载目录。展示的大小为根目录 Safetensors 权重大小。选「配置加载」会预填挂载路径、端口和容器名。核对引擎、GPU、显存比例和参数后保存或启动。已有关联服务可以直接启动。需要通过网关访问新服务时，核对并更新网关配置。
4. 新下载默认位于可写的 /srv/llm-ctl/llm-ctl-models，否则使用 Web 配置目录下的 models。可在启动前设置 LLM_MODEL_DIR 为专用空目录。请勿让多个 Web 进程共用下载目录。

当前支持公开仓库根目录下的 Transformers 配置、Safetensors 权重和常见分词器及代码文件，不递归下载其他版本、GGUF 或子目录。模型可能需要单独的引擎参数或额外文件。生成的服务默认不启用远程代码。Hugging Face 下载固定到预览时的提交，ModelScope 使用 master，仓库更新可能导致校验失败。模型库不修改或清理旧缓存。

### 推理性能与 API 用量

Web 聊天自动记录性能。希望将其他本机客户端也计入统计时，可将 OpenAI 客户端的 base_url 设为 `http://127.0.0.1:8765/v1`（如修改控制台端口请同步更改）。此入口支持 GET /v1/models 和 POST /v1/chat/completions、/v1/completions、/v1/responses、/v1/embeddings，向配置的 LiteLLM 网关转发 Authorization 头。两种 Completions 流默认请求 include_usage，保留客户端显式选项。上游拒绝自动添加的选项时回退。仅统计实际返回的用量。

性能页另列本机引擎 /metrics 启动以来的请求及 Token 累计，含直连和网关转发，不与控制台明细相加。vLLM 采用成功请求数。SGLang 新建和重建容器默认添加 --enable-metrics，已有容器需要重建才生效。引擎重启后计数重置。

- 首字延迟从 Web 后端开始转发计时，截止首次收到正文、思考或工具调用增量。生成速度按输出 Token 数扣除首段计数后除以首末内容增量时间差计算。首段无用量时按 1 Token 估算。分块、缓冲和网络会影响速度。这是转发端观测值。非流式响应只记录总耗时和返回的用量。
- 不用字符数或 SSE 包数代替 Token 数。引擎持续提供用量时可实时更新速度，只有最终用量时在结束后计算。无用量、单段输出等无法计算的值显示为 —。
- 统计按开始时间筛选。平均速度和 P95 只取成功且有对应数据的请求。总用量包括失败或取消前已回报的部分。最近 100 条明细与进行中请求分开展示。requests.sqlite 存在 Web 配置目录，写入时清理超过 30 天的记录。性能库不保存消息正文或密钥，原聊天历史仍单独保存在 chat.db。
- 容量规划默认使用均衡策略，在满足预留、并发和受保护模型原生上下文的条件下，搜索其余模型共同可用的最大上下文上限。也可切回原来的顺序优先策略。估算沿用 planner.py 的共享 KV 缓存口径，无法保证每个并发请求都能同时达到上下文上限。应用仅更新 Web 配置，重建容器后生效。

### 自动调度与模型对比（v1.3）

- 所有自动策略默认关闭。在「自动调度」逐个开启，保存在 Web 配置目录的 scheduler.json。修改服务配置后策略按原配置指纹失效，需要重新保存。Web 进程重启保留策略，但不接管已运行的容器。
- Web 聊天、模型对比或本机 /v1/chat/completions 请求可触发加载。网关模式需要网关已启动、路由正确，且请求模型名称与唯一服务别名相同。调度器按服务配置启动新容器或恢复已停止的容器，不自动重建。通过 /v1/models 核对模型就绪后转发。冷启动和调度等待计入首字延迟。加载串行执行，就绪超时从启动命令返回后计算，超时不会强制删除容器。
- 空闲卸载以最后一个经 Web 转发的请求结束为起点，每 15 秒检查。0 分钟关闭定时卸载。同卡显存不足时允许卸载是一项独立开关。两项都只停止本次进程自动启动且容器 ID、启动时间仍匹配的服务，保留容器和权重。外部直连请求无法计入，请避免在共享直连服务上启用卸载。
- 显存检查只支持单卡，GPU 编号为空时按 0 号卡估算，不会改变 Docker 的 GPU 绑定。按总显存乘以配置比例再加预留量做准入判断。若读数不足，按最久未使用顺序停止同卡允许让出显存且空闲满 30 秒的托管模型，逐个复查。仍不足时拒绝加载，不自动恢复已停止的模型。无读数时拒绝启用检查的冷启动。实际占用与估计值可能不同。
- 「模型对比」直接向 2–4 个服务发送同一问题，可选择顺序或并行。答案仅保留在本次页面会话，不写入聊天历史。请求指标写入原有性能库。历史表按模型别名和服务分组，展示成功数、首字 P95、平均速度和测速样本数。历史样本的提示词和并发量不同，不能当作统一基准测试。
