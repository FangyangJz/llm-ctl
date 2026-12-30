# 服务与网关配置

[返回首页](../README.md) · [存储与迁移](installation.md#配置与迁移) · [容量规划](CAPACITY.md)

## 配置生效顺序

Studio 默认读取 `~/.config/llm-ctl/web/config.json`，经典版读取 `~/.config/llm-ctl/config.json`。建议在界面里修改。需要手工编辑时，先停止控制台并备份原文件。

| 操作 | 对现有容器的影响 |
| --- | --- |
| 保存配置、应用容量方案 | 写入配置，运行中的进程仍使用原参数 |
| 启动 | 容器不存在时创建，已有容器沿用原参数 |
| 重启 | 重启已有容器，保留原挂载和启动参数 |
| 重建 | 删除同名容器及其可写层，再用当前配置创建 |
| 移除 Web 卡片 | 移除服务定义，保留容器和权重 |

两种界面可控制同一 Docker 容器。重建前在「命令」里核对镜像、端口、GPU 和挂载，确认没有正在使用该服务的客户端。

## 权重目录

默认存储根目录是 `/srv/llm-ctl`。可把自己的绝对路径写入 `~/.config/llm-ctl/storage-root`，重启控制台后生效。此文件仅影响默认路径，已经明确填写的 `cache_dir` 和 `config_path` 优先。

`cache_dir` 是宿主机目录，启动时挂载到容器内的 `/root/.cache/huggingface`。使用本地权重时，`model_path` 应是**容器内可见的路径**。从「本地模型」配置加载可以自动填入挂载信息。使用仓库 ID 时，请确认下载源和剩余空间。当前容器命令预设 `HF_ENDPOINT=https://hf-mirror.com`，按需要在环境变量中覆盖。

## 服务字段

| 字段 | 填写说明 |
| --- | --- |
| `id`、`name`、`kind` | 唯一服务 ID、显示名、引擎类型。类型为 `sglang`、`vllm` 或 `gateway`。 |
| `container`、`image`、`port` | 唯一容器名、镜像及未占用的端口。复现部署时建议固定镜像版本。 |
| `model_path`、`served_model_name` | 仓库 ID 或容器内路径，以及客户端请求时使用的模型别名。 |
| `gpus`、`tp` | GPU 编号字符串，如 `"0"` 或 `"0,1"`。空值向容器开放全部 GPU。当前仅 SGLang 命令生成器直接读取 `tp`。 |
| `mem_fraction` | SGLang 对应 `--mem-fraction-static`，vLLM 对应 `--gpu-memory-utilization`。两者控制的内存范围不同。 |
| `kv_cache_dtype`、`shm` | SGLang 的 KV 缓存类型，以及 Docker 共享内存大小。 |
| `env`、`extra_args` | 按 shell 分词规则解析环境变量和附加参数。含 JSON 的参数用单引号包住，保留内部双引号。 |
| `entrypoint` | 此字段追加在镜像名后。SGLang 留空时补入 `sglang serve`，自带启动入口的 vLLM 镜像通常留空。 |
| `cache_dir`、`config_path` | 前者用于模型缓存，后者用于网关 YAML。Studio 会将网关挂载路径指向 Web 副本。 |

## Qwen4 单卡解码配置

实测环境为 SGLang 1.0.1、Qwen4-35B-A3B-NVFP4，GPU 0 为 96 GB RTX PRO 6000，GPU 1 为 16 GB RTX 5060 Ti。该版本用容器内可见显卡的最小显存估算默认参数。两张卡都可见时，即使 `tp=1`，引擎也按 16 GB 选择了解码图上限 8。

下面是 GPU 0 专供 Qwen4 时的配置片段。保留原服务的端口、镜像、模型路径和其他必要参数。若另一引擎也要使用 GPU 0，请按下方双引擎示例重新分配显存，避免直接叠加 0.9 和 0.31。

```json
{
  "gpus": "0",
  "tp": "1",
  "mem_fraction": "0.9",
  "kv_cache_dtype": "fp8_e4m3",
  "extra_args": "--trust-remote-code --reasoning-parser qwen4 --tool-call-parser qwen4 --chunked-prefill-size 4096 --context-length 1048576 --cuda-graph-max-bs-decode 32"
}
```

只在信任模型仓库时启用 `--trust-remote-code`。已有服务可直接把「GPU 编号」设为 `0`，在附加参数中加入或更新 `--cuda-graph-max-bs-decode 32`。显存比例和上下文长度沿用自己的预算。保存后先暂停新请求，等在途请求结束，再选择**重建**。仅重启会沿用旧参数。

本次启动自动捕获了 `1、2、4、8、12、16、24、32` 八个档位。默认允许填充时，14 个请求一起解码可使用 16 档。超过 32 的普通解码批次会回退到常规执行，服务仍可接受更多请求。提高捕获上限会增加预热和显存开销，建议根据常见解码批量选择，并[检查实际命中情况](operations.md#检查解码是否使用-cuda-graph)。

## 双引擎示例

下面是完整配置示例，**不等同于首次启动的默认卡片**。默认的第二张卡片可能尚未填写模型路径。示例模型都在 GPU 0 上运行，请先用容量规划器核对预算。示例启用了 `--trust-remote-code`，仅用于已经审阅并信任的仓库。

```json
{
  "services": [
    {
      "id": "qwen4", "kind": "sglang", "name": "Qwen4 主力模型",
      "container": "sglang-qwen4", "image": "lmsysorg/sglang:latest",
      "port": 30001, "model_path": "nvidia/Qwen4-35B-A3B-NVFP4",
      "served_model_name": "qwen4-35b-a3b", "mem_fraction": "0.56", "tp": "1",
      "kv_cache_dtype": "fp8_e4m3", "gpus": "0",
      "extra_args": "--trust-remote-code --reasoning-parser qwen4 --tool-call-parser qwen4 --chunked-prefill-size 4096 --context-length 1048576"
    },
    {
      "id": "coder", "kind": "vllm", "name": "Cascade-3 代码/数学模型",
      "container": "vllm-cascade", "image": "vllm/vllm-openai:latest",
      "port": 30002, "model_path": "Xylolabs/Nemotron-Labs-Cascade-3-30B-A3B-NVFP4",
      "served_model_name": "cascade-3", "mem_fraction": "0.31", "tp": "1",
      "kv_cache_dtype": "", "gpus": "0",
      "extra_args": "--quantization modelopt_fp4 --trust-remote-code --max-num-seqs 8 --max-model-len 65536 --enable-auto-tool-choice --tool-call-parser qwen3_coder --mamba-ssm-cache-dtype float32 --default-chat-template-kwargs '{\"enable_thinking\":true,\"truncate_history_thinking\":false}' --reasoning-parser nano_v3 --reasoning-parser-plugin /root/.cache/huggingface/nano_v3_reasoning_parser.py",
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

### Cascade-3 启动前检查

- 这份示例使用 vLLM，并将最大并发设为 8、单请求长度设为 65,536。输入、模板和输出共同占用该长度。
- 工具调用使用 `--enable-auto-tool-choice` 和 `--tool-call-parser qwen3_coder`。推理解析插件应来自可信版本，放在 `cache_dir` 下的 `nano_v3_reasoning_parser.py`。可从 [模型仓库的脚本目录](https://huggingface.co/nvidia/Nemotron-Labs-Cascade-3-30B-A3B/tree/main/scripts) 核对来源。
- 这里保留 `--mamba-ssm-cache-dtype float32`。如果旧配置出现 `unrecognized arguments: --mamba-cache-mode align`，删除这一对参数后再重建。不同镜像支持的选项可能不同。

## LiteLLM 网关

「API 网关」中的「生成 YAML」会覆盖 Web 副本，包括手工增加的路由和认证设置。先备份，再核对每个 `model_name`、`api_base` 和引擎端口。若已有容器挂载的路径不同，需要重建才能切换挂载。

生成 YAML 时，Qwen4 的输入和输出上限取自 SGLang 的 `--context-length`，推理声明取自 `--reasoning-parser qwen4`。调整启动参数后需重新生成并加载 YAML，再同步 Pi。输入与输出共享同一个窗口。

下面是控制台生成的无密钥示例。网关默认使用主机网络，在所有网卡上监听。仅在受控网络使用，部署到共享环境前请设置认证和访问限制。

```yaml
model_list:
  - model_name: qwen4-35b-a3b
    model_info:
      max_input_tokens: 1048576
      max_output_tokens: 1048576
      supports_reasoning: true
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

在网关机器上确认实际配置文件和运行时超时。以下示例假定容器名为 `llm-gateway`。

```bash
docker inspect llm-gateway --format '{{range .Mounts}}{{println .Source .Destination}}{{end}}'
curl -fsS http://127.0.0.1:11434/router/settings
curl -fsS http://127.0.0.1:11434/v1/models
```

本机客户端使用 `http://127.0.0.1:11434/v1`。已授权的局域网客户端把回环地址替换为可达的网关主机名。`model` 必须匹配别名。无鉴权示例中，如果 SDK 强制要求填写密钥，可填占位值 `EMPTY`。具体请求见[客户端示例](../README.md#接入客户端)。
