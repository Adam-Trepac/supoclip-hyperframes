#!/usr/bin/env bash
# SupoClip Studio setup for macOS and Linux.
#
#   ./scripts/studio-setup.sh init      create .env (random secrets, your API keys), folders
#   ./scripts/studio-setup.sh start     build and start everything (first time: 15-30 min)
#   ./scripts/studio-setup.sh connect   after you made your account in the web app: link the MCP to it
#   ./scripts/studio-setup.sh status    show the containers
#
# Run it from the repo folder. Nothing here prints your API keys.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
ENV_FILE="$ROOT/.env"
PG="${SUPOCLIP_POSTGRES_CONTAINER:-supoclip-postgres}"  # database container (override only if renamed)

secret() { LC_ALL=C tr -dc 'a-f0-9' </dev/urandom | head -c 64; }

set_env() { # set_env KEY VALUE (replace the line or append it)
  local key="$1" value="$2" tmp
  touch "$ENV_FILE"
  tmp="$(mktemp)"
  awk -v k="$key" -v v="$value" 'BEGIN{done=0} $0 ~ "^[[:space:]]*"k"=" {print k"="v; done=1; next} {print} END{if(!done) print k"="v}' \
    "$ENV_FILE" >"$tmp" && mv "$tmp" "$ENV_FILE"
}

get_env() { [ -f "$ENV_FILE" ] && sed -n "s/^[[:space:]]*$1=//p" "$ENV_FILE" | tail -1 || true; }

read_secret() { local v; read -r -s -p "$1: " v; echo >&2; printf '%s' "$v"; }

need_docker() {
  docker version --format '{{.Server.Version}}' >/dev/null 2>&1 ||
    { echo "Docker is not running. Start Docker Desktop, wait until it says 'Engine running', then try again." >&2; exit 1; }
}

case "${1:-help}" in
  init)
    mkdir -p inbox output/studio output/supoclip
    if [ -f "$ENV_FILE" ]; then
      echo ".env already exists; keeping it. (Delete it first to start over.)"
    else
      cp .env.example "$ENV_FILE"
      for k in BETTER_AUTH_SECRET BACKEND_AUTH_SECRET APP_SETTINGS_ENCRYPTION_KEY; do set_env "$k" "$(secret)"; done
      echo "Created .env with fresh random secrets."
    fi
    set_env SELF_HOST true
    set_env WORKFLOWS_ACCESS all
    set_env BACKEND_CPU_ONLY true
    set_env TRANSCRIPTION_PROVIDER assemblyai
    set_env MEDIA_STORAGE local
    set_env YOUTUBE_MAX_HEIGHT 1080  # Full HD sources and clips
    set_env SUPOCLIP_MCP_REQUIRE_BEARER_AUTH false
    set_env SUPOCLIP_MCP_PUBLIC_URL http://localhost:9100
    set_env SUPOCLIP_APP_URL http://localhost:3107

    if [ -z "$(get_env ASSEMBLY_AI_API_KEY)" ]; then
      echo; echo "AssemblyAI turns speech into text with word timings (new accounts get free credits): https://www.assemblyai.com/"
      k="$(read_secret 'Paste your AssemblyAI API key (input is hidden)')"
      [ -n "$k" ] && set_env ASSEMBLY_AI_API_KEY "$k"
    fi
    echo; echo "Which AI picks the clips?"
    echo "  1) Google Gemini (has a free tier)   https://aistudio.google.com/apikey"
    echo "  2) OpenAI                            https://platform.openai.com/api-keys"
    echo "  3) Anthropic Claude                  https://console.anthropic.com/"
    echo "  4) OpenRouter (many models)          https://openrouter.ai/keys"
    echo "  5) keep what .env already has"
    read -r -p "Choose 1-5: " choice
    case "$choice" in
      1) var=GOOGLE_API_KEY; model=google-gla:gemini-3-flash-preview ;;
      2) var=OPENAI_API_KEY; model=openai:gpt-5.2 ;;
      3) var=ANTHROPIC_API_KEY; model=anthropic:claude-sonnet-5-5 ;;
      4) var=OPENROUTER_API_KEY; model=openrouter:anthropic/claude-sonnet-5.5 ;;
      *) var="" ;;
    esac
    if [ -n "$var" ]; then
      k="$(read_secret "Paste your $var (input is hidden)")"
      [ -n "$k" ] && set_env "$var" "$k"
      set_env LLM "$model"
    fi
    echo; echo "Done. Next: ./scripts/studio-setup.sh start"
    ;;
  start)
    need_docker
    [ -f "$ENV_FILE" ] || { echo "No .env yet. Run: ./scripts/studio-setup.sh init" >&2; exit 1; }
    mkdir -p inbox output/studio output/supoclip
    docker compose up -d --build
    echo; echo "Starting. Open http://localhost:3107 in a minute or two and create your account."
    echo "Then run: ./scripts/studio-setup.sh connect"
    ;;
  connect)
    need_docker
    rows="$(docker exec "$PG" psql -U supoclip -d supoclip -At -F '|' -c 'select id, email from users order by email' || true)"
    [ -n "$rows" ] || { echo "No account found yet. Open http://localhost:3107, sign up, then run this again." >&2; exit 1; }
    count="$(printf '%s\n' "$rows" | grep -c '|')"
    pick="$(printf '%s\n' "$rows" | head -1)"
    if [ "$count" -gt 1 ]; then
      printf '%s\n' "$rows" | awk -F'|' '{print "  " NR ") " $2}'
      read -r -p "Which account should Claude use? (number) " n
      pick="$(printf '%s\n' "$rows" | sed -n "${n}p")"
    fi
    set_env SUPOCLIP_USER_ID "${pick%%|*}"
    docker exec "$PG" psql -U supoclip -d supoclip -c "update feature_flags set web_enabled = true where key = 'workflows';" >/dev/null
    docker compose up -d mcp >/dev/null
    echo "Linked the MCP to ${pick#*|}."
    echo "Claude Code: open this folder and approve the 'supoclip' server (.mcp.json). Other apps: see docs/studio.md."
    ;;
  status) need_docker; docker compose ps ;;
  *) echo "usage: ./scripts/studio-setup.sh init | start | connect | status" ;;
esac
