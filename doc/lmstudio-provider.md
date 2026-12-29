# Pi 本地模型统一接入文档（lmstudio provider）

> 目标：**Pi 里的模型身份永远是 `lmstudio/<模型名>`**。后端换成 LM Studio、SGLang、vLLM、Ollama 或任意 OpenAI 兼容服务，**Pi 的配置一个字都不用改**。
>
> 本文档自包含：换机器时照着做即可，所有文件内容都收录在下面。
> 最后更新：2026-12-29（适配 Pi 1.12.0）

---

## 1. 架构

```
Pi (永远只认 lmstudio/<model>)
 │
 │  OpenAI 兼容协议 /v1
 ▼
本地端点（lmstudio.json 里的 url 指谁就是谁）
 │
 ├─ 方案 A：LiteLLM 网关（推荐，多后端聚合）──→ SGLang:30001 / SGLang:30002 / LM Studio:1234 / ...
 ├─ 方案 B：直连 LM Studio（:1234）
 └─ 方案 C：直连 SGLang / vLLM / Ollama 等
```

关键点：

- Pi 侧的 `lmstudio` provider 由一个**自定义扩展**注册，模型列表从端点的
  `/v1/models`（OpenAI 标准接口，LM Studio/SGLang/vLLM/LiteLLM 都支持）**动态发现**。
- 旧的 `pi-lmstudio` 扩展**不要用**：它探测的是 LM Studio 私有 API（`/api/v1/models`），
  后端一换就报 `Model not found`。装过就卸掉（见 §3 第 4 步）。
- 后端切换 = 改端点/网关的配置，Pi 无感。

## 2. 文件清单

| 文件 | 作用 | 谁生成 |
|---|---|---|
| `~/.pi/agent/extensions/lmstudio-gateway.ts` | 核心扩展：注册 `lmstudio` provider + 动态发现模型 | 手动放置（源码见 §3） |
| `~/.pi/agent/lmstudio.json` | 端点 url + 每模型元数据覆盖 | 手动（模板见 §3） |
| `~/.pi/agent/.lmstudio-models-cache.json` | 最后一次成功发现的模型列表（端点宕机时兜底） | 扩展自动写，**不用拷到新机** |
| `~/.pi/agent/settings.json` | `defaultProvider` / `defaultModel` / packages | 手动改两处（见 §3） |
| 网关配置（本机：`/srv/llm-ctl/SGLang/litellm_config.yaml`） | 方案 A 的后端聚合，机器相关 | 手动，示例见 §4 |

## 3. 新机器安装（5 步）

前提：Pi 已安装（`pi --version` 能跑）。

### 第 1 步：放置扩展

把下面内容保存为 `~/.pi/agent/extensions/lmstudio-gateway.ts`：

```typescript
// Local model identity provider: registers the provider "lmstudio" in Pi and
// discovers models dynamically from any OpenAI-compatible /v1/models endpoint
// (LiteLLM gateway, LM Studio, SGLang, vLLM, Ollama, ...).
//
// Goal: the model identity inside Pi (lmstudio/<model>) never changes when the
// backend behind the endpoint changes. Swap backends in the gateway config;
// Pi config stays untouched.
//
// Config: ~/.pi/agent/lmstudio.json
//   {
//     "url": "http://127.0.0.1:11434",          // endpoint root (no /v1 suffix needed)
//                                               // may be "$ENV_VAR" for per-machine env config
//     "models": {                                // optional per-model metadata overrides
//       "qwen4-35b-a3b": { "reasoning": true, "contextWindow": 1048576, "maxTokens": 65536 }
//     }
//   }
//
// A cache of the last successful model list is kept at
// ~/.pi/agent/.lmstudio-models-cache.json so the provider still exists when
// the endpoint is temporarily down.
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";

const CONFIG_PATH = path.join(os.homedir(), ".pi", "agent", "lmstudio.json");
const CACHE_PATH = path.join(os.homedir(), ".pi", "agent", ".lmstudio-models-cache.json");
const DEFAULT_URL = "http://127.0.0.1:1234";
const PROVIDER_NAME = "lmstudio";
const FETCH_TIMEOUT_MS = 5000;

interface ModelOverride {
  name?: string;
  reasoning?: boolean;
  input?: string[];
  contextWindow?: number;
  maxTokens?: number;
}

interface Config {
  url?: string;
  models?: Record<string, ModelOverride>;
}

interface RawModel {
  id: string;
  max_input_tokens?: number;
  max_output_tokens?: number;
  context_length?: number;
}

function resolveValue(value: string): string {
  return value.startsWith("$") ? (process.env[value.slice(1)] ?? value) : value;
}

function readConfig(): Config {
  try {
    if (fs.existsSync(CONFIG_PATH)) {
      return JSON.parse(fs.readFileSync(CONFIG_PATH, "utf8"));
    }
  } catch (error) {
    console.error(`[lmstudio] failed to read ${CONFIG_PATH}:`, error);
  }
  return {};
}

function readCache(): RawModel[] | null {
  try {
    if (fs.existsSync(CACHE_PATH)) {
      const data = JSON.parse(fs.readFileSync(CACHE_PATH, "utf8"));
      if (Array.isArray(data)) return data as RawModel[];
    }
  } catch {
    // ignore corrupt cache; treat as empty
  }
  return null;
}

function writeCache(raw: RawModel[]) {
  try {
    fs.writeFileSync(CACHE_PATH, JSON.stringify(raw, null, 2));
  } catch {
    // cache is best-effort
  }
}

function mapModels(raw: RawModel[], overrides: Record<string, ModelOverride>) {
  return raw.map((m) => {
    const ov = overrides[m.id] ?? {};
    return {
      id: m.id,
      name: ov.name ?? m.id,
      reasoning: ov.reasoning ?? false,
      input: ov.input ?? ["text"],
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
      contextWindow: ov.contextWindow ?? m.max_input_tokens ?? m.context_length ?? 32768,
      maxTokens: ov.maxTokens ?? m.max_output_tokens ?? 8192,
    };
  });
}

async function fetchRawModels(url: string, signal?: AbortSignal): Promise<RawModel[]> {
  const response = await fetch(`${url}/v1/models`, { signal });
  if (!response.ok) throw new Error(`endpoint returned HTTP ${response.status}`);
  const data = (await response.json()) as { data?: RawModel[] };
  const list = Array.isArray(data.data) ? data.data : [];
  return list.filter((m) => typeof m?.id === "string" && m.id.length > 0);
}

export default async function (pi: ExtensionAPI) {
  const config = readConfig();
  const url = resolveValue(config.url || DEFAULT_URL).replace(/\/+$/, "");
  const overrides = config.models ?? {};

  // Initial catalog: live endpoint first, cached list as fallback so the
  // provider still exists (with last-known models) when the endpoint is down.
  let raw: RawModel[];
  try {
    raw = await fetchRawModels(url, AbortSignal.timeout(FETCH_TIMEOUT_MS));
    writeCache(raw);
  } catch (error) {
    console.error(`[lmstudio] discovery from ${url} failed, falling back to cache:`, error);
    raw = readCache() ?? [];
  }

  pi.registerProvider(PROVIDER_NAME, {
    name: "LM Studio (local gateway)",
    baseUrl: `${url}/v1`,
    apiKey: "***",
    api: "openai-completions",
    models: mapModels(raw, overrides),
    async refreshModels({ signal }) {
      try {
        const fresh = await fetchRawModels(url, signal);
        writeCache(fresh);
        return mapModels(fresh, overrides);
      } catch {
        return mapModels(readCache() ?? [], overrides);
      }
    },
  });
}
```

### 第 2 步：写配置 `~/.pi/agent/lmstudio.json`

```json
{
  "url": "http://127.0.0.1:1234",
  "models": {}
}
```

字段说明：

- `url`：端点根地址，**不用带 `/v1`**。写 `$VAR` 形式（如 `"$LOCAL_LLM_URL"`）则从环境变量取值，
  适合多台机器共用同一份配置、各自指路。默认值 `http://127.0.0.1:1234`（LM Studio）。
- `models`：可选的每模型元数据覆盖。端点的 `/v1/models` 通常不报 reasoning/上下文长度，
  在这里补齐。可用字段：`name`、`reasoning`、`input`、`contextWindow`、`maxTokens`。
  键必须和端点返回的模型 id 完全一致。

参考（当前这台机器的实际配置，走 LiteLLM 网关）：

```json
{
  "url": "http://127.0.0.1:11434",
  "models": {
    "qwen4-35b-a3b": {
      "name": "Qwen4 35B A3B (NVFP4)",
      "reasoning": true,
      "contextWindow": 1048576,
      "maxTokens": 65536
    },
    "cascade-3": {
      "name": "Cascade-3 30B A3B (NVFP4)",
      "reasoning": true,
      "contextWindow": 262144,
      "maxTokens": 65536
    }
  }
}
```

### 第 3 步：改 `~/.pi/agent/settings.json`（两处）

```json
"defaultProvider": "lmstudio",
"defaultModel": "<你常用的模型 id>"
```

### 第 4 步：如果装过旧的 pi-lmstudio 包，卸掉

```bash
pi remove npm:pi-lmstudio
```

（不卸会和自定义扩展抢 `lmstudio` 这个 provider 名，导致行为混乱。）

### 第 5 步：验证

```bash
pi --list-models lmstudio
```

应列出端点上的所有模型（含 context/max-out/thinking 列）。然后重启 Pi（或 `/reload`），
`/model` 里选 `lmstudio/...` 即可。

## 4. 三种后端接法

### 方案 A：LiteLLM 网关聚合（本机现状，推荐多后端时用）

网关把 SGLang、LM Studio 等聚到一个端口，Pi 只认网关。本机网关配置
`/srv/llm-ctl/SGLang/litellm_config.yaml`：

```yaml
model_list:
  - model_name: qwen4-35b-a3b
    litellm_params:
      model: openai/qwen4-35b-a3b          # openai/ = 任意 OpenAI 兼容后端
      api_base: http://127.0.0.1:30001/v1  # SGLang Qwen4
      api_key: EMPTY
  - model_name: cascade-3
    litellm_params:
      model: openai/cascade-3
      api_base: http://127.0.0.1:30002/v1  # SGLang Cascade-3
      api_key: EMPTY
  # 要挂 LM Studio 的模型，加一条（LiteLLM 原生支持 lm_studio/ 前缀）：
  # - model_name: 网关里显示的名字
  #   litellm_params:
  #     model: lm_studio/<LM-Studio里的模型key>
  #     api_key: lmstudio
  # 并给网关进程设环境变量 LM_STUDIO_API_BASE=http://127.0.0.1:1234
general_settings:
  dangerously_permit_weak_or_unset_master_key: true
```

启动：`litellm --config /path/to/litellm_config.yaml --host 0.0.0.0 --port 11434`
（本机跑在 Docker 容器里，host 网络）。`lmstudio.json` 的 url 指向 `http://127.0.0.1:11434`。

**换后端 = 只改这份 yaml**，Pi 无感。

### 方案 B：直连 LM Studio（不用网关）

LM Studio 本身就说 OpenAI 协议。`lmstudio.json`：

```json
{ "url": "http://127.0.0.1:1234" }
```

前提：LM Studio 的本地服务（Server）已开启。在 LM Studio 里换模型/加载模型后，
Pi 打开 `/model` 或重启即可看到新列表。

### 方案 C：直连 SGLang / vLLM / Ollama

同上，url 换成对应端口即可（SGLang 默认 `:30000` 或自定义；vLLM `:8000`；Ollama `:11434`）。
注意 Ollama 的默认端口也是 11434，和本机 LiteLLM 网关撞端口时只能留一个。

## 5. 日常操作速查

| 想做什么 | 操作 | Pi 配置要动吗 |
|---|---|---|
| 换后端（SGLang ↔ LM Studio ↔ vLLM） | 改网关 yaml 或 `lmstudio.json` 的 url | **否** |
| 端点上新增模型 | 无需操作，`/model` 刷新或重启自动出现 | **否** |
| 给模型补 reasoning/上下文等元数据 | `lmstudio.json` 的 `models` 里加覆盖项 | 仅这一个文件 |
| 改默认模型 | `settings.json` 的 `defaultModel`（或 `/model` 里 Ctrl+S 保存） | settings.json |
| 端点临时宕机 | 不用管：扩展用缓存兜底，provider 仍在 | 否 |
| 彻底清掉缓存 | 删 `~/.pi/agent/.lmstudio-models-cache.json` | — |

## 6. 排障

| 症状 | 原因 | 处理 |
|---|---|---|
| `Model not found: lmstudio/xxx` | 端点不可达且无缓存；或模型确实不在端点上 | `curl <url>/v1/models` 确认端点活着、模型在列表里；看 Pi 启动日志有无 `[lmstudio] discovery ... failed` |
| 模型列表是旧的 | 刷新时机问题 | 打开 `/model`（会触发 refreshModels）或重启 Pi |
| 出现两个 `lmstudio` provider 行为怪 | 旧 pi-lmstudio 包还在 | `pi remove npm:pi-lmstudio` 后重启 |
| context/thinking 显示不对 | 端点 `/v1/models` 没报这些字段 | 在 `lmstudio.json` 的 `models` 覆盖里补 |
| 直连 LM Studio 却走了网关（或反之） | url 指错 | 核对 `lmstudio.json`；注意 `$VAR` 写法需要环境变量真实存在 |

## 7. 设计要点（为什么这么做）

1. **身份与后端解耦**：Pi 只认识 `lmstudio` 这个名字 + 一个 url。后端怎么换，
   只要新后端说 OpenAI 协议，Pi 这边零改动。
2. **动态发现而非静态列表**：模型列表来自端点 `/v1/models`，所以上游加模型
   Pi 自动跟进；静态写死（models.json）则会漂移。
3. **缓存兜底**：端点宕机时扩展回退到最后一次成功的模型列表，`/model` 里
   provider 不会凭空消失，配置始终"看起来是对的"。
4. **元数据覆盖**：OpenAI 协议不携带 reasoning/上下文信息，用 `lmstudio.json`
   的 `models` 段按模型 id 补齐，只影响显示与 Pi 的行为参数，不影响发现逻辑。
5. **不依赖 LM Studio 私有 API**：旧 pi-lmstudio 扩展探测 `/api/v1/models`
   （LM Studio 专属），这就是"后端一换就 Model not found"的根源；本方案只用
   OpenAI 标准接口，任何兼容端点通吃。
