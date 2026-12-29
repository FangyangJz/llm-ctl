# llm-ctl —— 双引擎 LLM 服务桌面控制台

纯 Python 标准库（tkinter）写的图形化管理工具：在一台工作站上管理 **SGLang / vLLM 双引擎**的多个 LLM 容器服务，外加 **LiteLLM 统一网关**，一键启停、显存监控、日志查看、聊天测试、网关配置生成。

部署示例：在同一台工作站运行 SGLang 与 vLLM，通过 LiteLLM 提供统一入口。

示例存储根目录为 `/srv/llm-ctl`。如需自定义，将绝对路径写入 `~/.config/llm-ctl/storage-root`，显式配置的路径优先。

## 功能特性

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
| `~/Applications/llm-ctl-x86_64.AppImage` | **成品**（约 13.6MB，自包含 Python+tkinter） |
| `~/.local/share/applications/llm-ctl.desktop` | 应用菜单入口 |
| `~/.local/share/icons/hicolor/scalable/apps/llm-ctl.svg` | 应用图标 |
| `~/.config/llm-ctl/config.json` | **服务定义**（所有模型卡片参数） |
| `~/.config/llm-ctl/app.log` | 操作日志 |

## 部署到新电脑

### 目标机器要求

| 项 | 要求 |
|---|---|
| 系统 | 任何主流 Linux x86_64（Ubuntu 22.04+ 最省心） |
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

```bash
sudo apt install python3-tk                    # tkinter(唯一系统依赖)
pip install --user pyinstaller                 # 构建工具
git clone <你的仓库地址> && cd ~/llm-ctl     # appimagetool 缺失时 build.sh 自动下载
# (手动下载备用: https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage → 放入 build/)
# ⚠️ 构建前必须杀掉运行中的实例,否则报 sfs_mksquashfs error:
pkill -f 'llm-ctl-x86_64' || true
./build.sh                                     # 产物: ~/Applications/llm-ctl-x86_64.AppImage
```

`build.sh` 流程：PyInstaller `--onefile --windowed` → 组装 AppDir（二进制+图标+.desktop+AppRun）→ `appimagetool` 打包。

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
