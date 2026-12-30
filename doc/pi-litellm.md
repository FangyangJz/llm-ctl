# Pi Agent 通过 Tailscale 使用本机 LiteLLM

[返回首页](../README.md) · [网关配置](configuration.md#litellm-网关) · [自定义 lmstudio 提供方](lmstudio-provider.md)

本例的默认模型为 `litellm/qwen4-35b-a3b`，网关根地址为 `http://gateway.example.invalid:11434`。此地址供已获准访问网关的 Tailscale 客户端使用。控制台的 8765 端口仅供本机使用。

下文以 pi-provider-litellm 5.1.0 为例。请将 gateway.example.invalid 替换为自己的网关主机名或 Tailscale 地址。

## 在新机器上配置

使用运行 Pi 的普通用户执行以下命令。远程非交互式 SSH 可能没有加载 Node 或 Pi 的 PATH，可先用交互终端确认 `command -v pi node npm`。

### 1. 检查连通性并备份

```bash
pi --version
curl --noproxy '*' -fsS --max-time 15 http://gateway.example.invalid:11434/v1/models
(
  set -eu
  umask 077
  cd ~/.pi/agent
  b="backups/litellm-$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$b"
  for f in settings.json models.json lmstudio.json npm/package.json npm/package-lock.json; do
    if test -f "$f"; then cp -p "$f" "$b/"; fi
  done
  echo "$PWD/$b"
)
```

列表里有模型仅表示网关配置了该别名。比如 cascade-3 即使服务未启动也可列出。

### 2. 安装插件并清理旧入口

```bash
pi list
pi install npm:pi-provider-litellm@5.1.0
```

若 npm 镜像提示 ETARGET，可单次使用官方源，不必修改全局配置。

```bash
npm_config_registry=https://registry.npmjs.org pi install npm:pi-provider-litellm@5.1.0
```

如果 `pi list` 仍列出 `npm:pi-lmstudio`，运行 `pi remove npm:pi-lmstudio`。若设置中已取消注册但 npm 目录仍有残留，在 `~/.pi/agent/npm` 下先运行 `npm uninstall pi-lmstudio --legacy-peer-deps --ignore-scripts --dry-run`，核对只移除该包后去掉 `--dry-run` 执行。将旧 lmstudio.json 移到备份目录即可。无需删除其他提供方或凭证。

### 3. 合并设置

将以下字段合并到 `~/.pi/agent/settings.json`，保留安装命令写入的 packages、既有主题、其他插件和提供方。不要用片段覆盖整个文件。

```json
{
  "defaultProvider": "litellm",
  "defaultModel": "qwen4-35b-a3b",
  "litellm": {
    "providers": {
      "litellm": {
        "baseUrl": "http://gateway.example.invalid:11434",
        "allowInsecureHttp": true,
        "apiKey": "local"
      }
    },
    "skills": { "enabled": false },
    "mcp": { "enabled": false },
    "budget": { "enabled": false }
  }
}
```

当前网关不要求真实密钥，local 是占位值。仅对此提供方允许 HTTP，不要将真实第三方凭证填入这里。若曾用 /login litellm 登录其他地址，检查已保存的登录配置，必要时重新登录此网关。不要把 auth.json 拷贝给其他用户。

将以下内容合并到 `~/.pi/agent/models.json`。不存在时可用此内容新建。

```json
{
  "providers": {
    "litellm": {
      "modelOverrides": {
        "qwen4-35b-a3b": {
          "contextWindow": 1048576,
          "maxTokens": 1048576,
          "reasoning": true
        }
      }
    }
  }
}
```

Qwen4 默认窗口为 1,048,576 tokens。两个字段共享同一额度，输入、历史、模板、推理和正文合计不能超过窗口。直接调用 API 时，显式传入的 `max_tokens` 不能超过扣除输入后的剩余额度，否则 SGLang 会返回 HTTP 400。若引擎使用更小的窗口，请同步调低这两个字段。

### 4. 刷新并验证默认路由

重启已打开的 Pi 进程。在慢速中继链路上建议显式刷新一次，让 Pi 保存目录。交互模式可用 `/litellm-refresh litellm`。

```bash
LITELLM_DISCOVERY_TIMEOUT_MS=25000 pi --no-session --no-tools --no-context-files --no-skills -p '/litellm-refresh litellm' </dev/null
LITELLM_VERBOSE_DISCOVERY=1 pi --list-models litellm
pi --no-session --no-tools --no-skills --no-context-files --mode json -p 'Reply only PI_OK.' </dev/null | python3 -c '
import json, sys
ok = False
for line in sys.stdin:
    event = json.loads(line)
    msg = event.get("message", {})
    if event.get("type") == "message_end" and msg.get("role") == "assistant":
        route = (msg.get("provider"), msg.get("model"), msg.get("stopReason"))
        text = "".join(x.get("text", "") for x in msg.get("content", []) if x.get("type") == "text")
        print(*route, text)
        ok = route == ("litellm", "qwen4-35b-a3b", "stop") and text.strip() == "PI_OK"
sys.exit(not ok)'
```

预期返回 `litellm qwen4-35b-a3b stop PI_OK`。只看回答内容可能漏掉回退到其他提供方的情况。已有对话若仍使用旧模型，在 /model 中重新选择。

## 常见问题

| 现象 | 处理 |
|---|---|
| TLS wrong version number | 11434 使用 HTTP，检查是否误存成 HTTPS |
| /api/v1/models 返回 404 | 检查旧 pi-lmstudio 插件和地址中的 /api 前缀 |
| Unknown provider 或首次启动没模型 | 5.1.0 插件启动发现最多等待 3 秒。按上方命令显式刷新，检查是否从 Pi 的模型库读出模型 |
| ContextWindowExceededError | 检查 models.json 覆盖值，确认客户端的上下文和输出限制与当前引擎一致 |
| /v1/skills、/mcp 或预算查询报错 | 当前网关未配置这些扩展服务，保留上述三个关闭选项 |

回退时，先退出 Pi，再按备份恢复原插件和 settings.json。原先没有 models.json 时，仅移除本次添加的模型覆盖项。保留后续新增的配置。
