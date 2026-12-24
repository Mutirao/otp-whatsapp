#!/usr/bin/env bash
# Sobe, para o teste local do T2b, dois containers:
#  - t2b-mock-evolution: mock da Evolution, na rede do Supabase local, publicado em 127.0.0.1:8091;
#  - t2b-ponte: a imagem otp-whatsapp:dev, no namespace de rede do Auth (o gotrue chama
#    http://localhost:8090; o ufw do host barra container -> host).
# Uso: sobe_ponte.sh start|stop
set -euo pipefail
PONTE="$(cd "$(dirname "$0")/.." && pwd)"
cd "${T2B_DIR:-/home/lucas/.hermes/cache/scratch/t2b}"
case "${1:-start}" in
start)
  set -a; . ./segredos.env; set +a
  export MOCK_APIKEY="$T2B_EVOLUTION_APIKEY" HOOK_SECRET="$T2B_HOOK_SECRET" EVOLUTION_APIKEY="$T2B_EVOLUTION_APIKEY"
  docker rm -f t2b-mock-evolution t2b-ponte >/dev/null 2>&1 || true
  docker run -d --name t2b-mock-evolution --network supabase_network_t2b-supa -p 127.0.0.1:8091:8091 \
    -e MOCK_APIKEY -e PORT=8091 -e HOST=0.0.0.0 -v "$PONTE/dev:/dev-mock:ro" --user 1000 \
    node:22-alpine node /dev-mock/mock-evolution.js >/dev/null
  docker run -d --name t2b-ponte --network container:supabase_auth_t2b-supa \
    -e HOOK_SECRET -e EVOLUTION_APIKEY -e EVOLUTION_URL=http://t2b-mock-evolution:8091 \
    -e EVOLUTION_INSTANCIA=rede -e PORT=8090 -e HOST=127.0.0.1 otp-whatsapp:dev >/dev/null
  sleep 1; docker logs t2b-ponte
  ;;
stop)
  docker rm -f t2b-mock-evolution t2b-ponte >/dev/null 2>&1 || true
  ;;
esac
