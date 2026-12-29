#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077

# Run in the user's service manager so the console survives terminal closure.
if [[ ${1:-} == --background ]]; then
    options=()
    for key in LLM_WEB_HOME LLM_WEB_PORT LLM_MODEL_DIR; do
        if [[ -v $key ]]; then
            options+=("--setenv=$key=${!key}")
        fi
    done
    exec systemd-run --user --unit=llm-ctl-web --collect --service-type=exec \
        --working-directory="$PWD" "${options[@]}" "$PWD/web/start.sh"
fi

if [[ ! -x web/.venv/bin/python ]]; then
    python3 -m venv web/.venv
fi
if [[ ! -e web/.venv/.ready || web/requirements.txt -nt web/.venv/.ready ]]; then
    web/.venv/bin/python -m pip install -r web/requirements.txt
    touch web/.venv/.ready
fi
if [[ web/LoadTrend.tsx -nt web/dist/index.html || web/Models.tsx -nt web/dist/index.html || web/stream.ts -nt web/dist/index.html || web/Performance.tsx -nt web/dist/index.html || web/Catalog.tsx -nt web/dist/index.html || ! -e web/dist/index.html || web/main.tsx -nt web/dist/index.html || web/style.css -nt web/dist/index.html || web/index.html -nt web/dist/index.html || web/package-lock.json -nt web/dist/index.html ]]; then
    (cd web && npm ci && npm run build)
fi
export LLM_WEB_PORT="${LLM_WEB_PORT:-8765}"
# Only refresh membership for an already-authorized local Docker user.
socket=/var/run/docker.sock
if [[ -S $socket && ! -w $socket && -z ${DOCKER_HOST:-} && -z ${DOCKER_CONTEXT:-} ]] &&
   [[ $(stat -c %G "$socket") == docker ]] &&
   [[ " $(id -nG "$(id -un)") " == *" docker "* ]] &&
   command -v sg >/dev/null && [[ $(docker context show 2>/dev/null) == default ]]; then
    if sg docker -c 'test -w /var/run/docker.sock' </dev/null 2>/dev/null; then
        exec sg docker -c 'exec web/.venv/bin/python -m uvicorn web.server:app --host 127.0.0.1 --port "$LLM_WEB_PORT" --no-access-log' </dev/null
    fi
    echo '当前会话无法切换到已有的 docker 组。可使用 ./web/start.sh --background 或重新登录。' >&2
fi
exec web/.venv/bin/python -m uvicorn web.server:app --host 127.0.0.1 --port "$LLM_WEB_PORT" --no-access-log
