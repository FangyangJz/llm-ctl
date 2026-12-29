# 容量账本（Capacity Ledger）

> 以下为容量计算示例，具体数值需按引擎版本及启动日志校正。
> 结论速览：**并发超了是降速（排队）不是报错；报错只有三种情况（见下）。**

## 一、并发超限时到底发生什么？

### 引擎层：排队降速，永不因并发拒绝

SGLang（qwen4，server_args 实证）：

- `max_queued_requests: None` → **等待队列无上限**，超出的请求排队，HTTP 连接保持打开
- `schedule_policy: fcfs` → 先到先服务
- `retraction_policy: length` → KV 紧张时**回撤**最长请求（释放其 KV，稍后重算）——还是降速，不是拒绝
- `chunked_prefill_size: 4096` → 超长 prompt 分块预填，decode 不被饿死

vLLM（cascade）：`--max-num-seqs 32` 之外的请求进 waiting queue，同样排队；KV 不足时 preemption（重算/换出）。

### 报错只有三种情况

| 情况 | 表现 |  示例 |
|---|---|---|
| ① 单请求长度 > context-length | 400 立即拒绝 | ✅ 上下文超限（宣传 1M 实际 464K） |
| ② 排队太久，超过网关/客户端超时 | 504/timeout（LiteLLM 默认超时未显式配置，数百秒量级） | 并发长期过载时的最终表现 |
| ③ 显存 OOM 崩溃 | 容器退出 | 配额配错时（如 SGLang 跑 cascade） |

**对 Agent 集群的含义**：30~50 个 Agent 同时说话，超出容量的部分不会失败，只会everyone变慢；慢到网关超时才表现为报错。所以「并发预算」的本质是**延迟预算**，不是成功率预算。

## 二、实测内存账本

### qwen4-35B-A3B (SGLang, fp8 KV) —— 日志精确值

| 项 | 值 | 日志证据 |
|---|---|---|
| 权重 | **43.24 GB** | `Load weight end ... mem usage=43.24 GB`（NVFP4 混合精度，比纯 4bit 大） |
| Mamba 状态缓存 | 4.13 GB / 68 槽（62MB/槽） | `Mamba Cache is allocated. max_mamba_cache_size: 68, conv 0.09GB, ssm 4.04GB` |
| 每请求 mamba 状态 | 5 槽 = 310 MB | `5 state slots per request` |
| **并发硬上限** | **13** = ⌊68÷5⌋ | `max_running_requests is capped to 13 by the mamba state cache` |
| KV 池（@0.56） | 4.42 GB = **464,320 tokens** | `KV Cache is allocated ... #tokens: 464320, K 2.21GB, V 2.21GB` |
| KV 每 token | **10.05 KB**（fp8，10 个全注意力层） | 4.42GB ÷ 464320；架构：40 层 ÷ full_attention_interval 4 = 10 层 × 2 KV头 × 256 dim × 2(K+V) × 1B |
| 池外空闲 | 41.22 GB | `Memory pool end. avail mem=41.22 GB` |

### cascade-3-30B-A3B (vLLM, NVFP4) —— 估算值，⚠️ 待重启后日志校正

| 项 | 值 | 来源 |
|---|---|---|
| 权重 | ~20.9 GB | 加载记录 |
| KV 池（@util 0.40） | 16.62 GiB ≈ **262K tokens** | 日志（并行会话据此设 contextWindow=262144） |
| KV 每 token | **~66-68 KB**（比 qwen4 贵 6.8 倍！） | 16.62GiB ÷ 262K |
| 并发上限 | 32（`--max-num-seqs`，我们设的） | config |
| 架构 | 52 层混合（mamba+attention），2 KV 头 × 128 dim，bf16 | 权重目录 config.json |

> ⚠️ 66-68KB/token 与「13 层注意力 × bf16」的理论值（~13KB）对不上，可能含 fp32 状态或 vLLM 对混合架构的额外记账。**重启后看 `docker logs vllm-cascade | grep -i "KV cache size"` 校正此表。**

## 三、容量公式

```
静态预算   = fraction × 显存总量
KV 池     = 静态预算 − 权重 − mamba缓存 − CUDA graph/激活(~2-3GB)
KV tokens = KV 池 ÷ 每token KV
真实并发   = min(引擎并发上限, KV tokens ÷ 平均每请求上下文)
共存红线   = 各模型 fraction 之和 ≤ 0.95（留 OOM 余量）
```

## 四、场景推演（96GB 单卡）

### qwen4 想要原生 1M 上下文
- 需 KV ≈ 1M × 10.05KB ≈ **10 GB**（现在 4.42GB，缺口 +5.6GB）
- `--mem-fraction-static` 0.56 → **~0.62-0.65** 即可（权重+mamba 固定 ~47.4GB 不变）
- ✅ 独占可行；❌ 与 cascade(0.40) 共存：0.62+0.40 ≈ 1.02 超红线

### qwen4 想要 30~50 并发（每 Agent 平均 32K 上下文）
- mamba 是瓶颈：30 并发需 150 槽 ≈ 9.3GB；50 并发需 250 槽 ≈ 15.5GB
- KV：30×32K=960K tokens ≈ 9.6GB；50×32K=1.6M ≈ 16.5GB
- 总预算：30 并发 ≈ 43.24+9.3+9.6+3 ≈ **65GB → fraction 0.68**；50 并发 ≈ **78GB → fraction 0.82**
- 提并发三杠杆（SGLang 日志原文给的）：
  1. `--max-mamba-cache-size` 调大（直接加槽位，吃预算）
  2. `--mamba-full-memory-ratio` 调大（mamba 占静态预算比例）
  3. `--mamba-ssm-dtype bfloat16`（状态减半 → 槽位翻倍）⚠️ 在 NemotronH 上触发过 dtype 崩溃，qwen4 是不同模型，**改前必须先单独试**
- ❌ 以上任一都与 cascade 共存冲突

### cascade 想要原生 1M 上下文
- 需 KV ≈ 1M × 68KB ≈ **68 GB** → util ≈ (68+20.9)/96 ≈ **0.92**
- ❌ 共存完全不可能；⚠️ 独占也差一点（0.92×96=88.3 < 88.9 需求）
- 实验方向：若 vLLM 支持 cascade 用 fp8 KV（`--kv-cache-dtype fp8`），需求砍半到 ~34GB → util ~0.6 可行（ SGLang 对混合架构 fp8 KV 不兼容，vLLM 未验证）
- 现实目标：**262K 上下文 + 32 并发上限**（示例配置），或降并发保上下文

### 共存预算示例
- qwen4 0.56 + cascade 0.40 = 0.96 预算，实际占用 ~77GB/96GB
- qwen4：13 并发硬上限，KV 464K（13 × 35K 平均上下文刚好）
- cascade：32 并发上限，KV 262K（32 × 8K 刚好；32K 上下文时只够 ~8 并发）

## 五、对 30~50 Agent 目标的现实结论

1. **示例配置的真实并发能力：qwen4 13 + cascade 32**，50 个 Agent 同时活跃必然排队（降速不报错，但延迟失控后网关超时会变报错）
2. 想真扛 30~50：qwen4 **独占整卡** + mamba 扩槽 + fraction 提到 0.68~0.82；cascade 让位（或接受它只有 8~32 并发的弹性空间）
3. 折中现实方案：**控制每 Agent 上下文**（pi 的 maxTokens=65536 已限流输出；历史压缩策略决定输入规模）——上下文越小，同样 KV 池能养的 Agent 越多
4. 排队可视化：给 app 加「队列体检」——vLLM 有现成 Prometheus `/metrics`（`num_requests_running`/`num_requests_waiting`/`gpu_cache_usage_perc`）；SGLang 需开 `--enable-metrics`。把「隐形降速」变成仪表盘上的可见数字

## 六、待验证清单（重启后）

- [ ] `docker logs vllm-cascade | grep -i "KV cache size"` → 校正 cascade 每 token 值与真实容量
- [ ] qwen4 按新配置重建（`--context-length 464320`）→ 日志确认 `max_total_num_tokens` 与宣传一致
- [ ] 工具调用验收（tool_calls 字段）
- [ ] （可选实验）qwen4 `--mamba-ssm-dtype bfloat16` 单独试崩不崩 → 决定并发杠杆 3 是否可用
