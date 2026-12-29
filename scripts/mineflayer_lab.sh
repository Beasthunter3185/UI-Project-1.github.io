#!/usr/bin/env bash
# A throwaway place to work on mineflayer: a cloud session or WSL2, never the Windows account itself.
# It runs other people's code and starts Mojang's server, which means accepting https://aka.ms/MinecraftEULA.
# Needs git, Node 22 or newer, and Java (21 for Minecraft up to 1.21.11, 25 for 26.1).
#
#   scripts/mineflayer_lab.sh setup [folder]          clone and install
#   scripts/mineflayer_lab.sh quick VERSION [test]    simulated server, about 20 s
#   scripts/mineflayer_lab.sh server VERSION [test]   real server, about 1 min for all tests
set -euo pipefail
HOME_DIR="${MINEFLAYER_DIR:-$HOME/mineflayer-lab}"
# Node's downloader ignores a proxy without this. The Java settings of a cloud session break some servers' output.
export NODE_USE_ENV_PROXY=1 MC_SERVER_JAR_DIR="${MC_SERVER_JAR_DIR:-$HOME/.cache/minecraft-servers}"
unset JAVA_TOOL_OPTIONS _JAVA_OPTIONS

run() { cd "$HOME_DIR"; npm run --silent mocha_test -- --retries 3 -g "mineflayer_$1 ${2//./\\.}v .*${3:-}"; }

case "${1:-}" in
  setup)
    HOME_DIR="${2:-$HOME_DIR}"
    [ -e "$HOME_DIR" ] || git clone --depth 50 https://github.com/PrismarineJS/mineflayer "$HOME_DIR"
    cd "$HOME_DIR" && npm install --no-audit --no-fund ;;
  quick) run internal "${2:?which Minecraft version?}" "${3:-}" ;;
  server) mkdir -p "$MC_SERVER_JAR_DIR"; run external "${2:?which Minecraft version?}" "${3:-}" ;;
  *) sed -n '2,9p' "$0"; exit 2 ;;
esac
