#!/bin/bash
# Prepares AgentBox, the WSL2 system in which code of strangers runs (worker_node/box.py). Runs as its root, from Agent Worker.
# May run again at any time.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
VERSION=1
NODE=v24.24.0
NODE_SHA=e18f625c59096773a08eabc889e41a9b44a265478ca3ad36441b66f8216dde17

# Nothing of Windows inside: no drives, no Windows programs, no Windows PATH.
cat > /etc/wsl.conf <<'CONF'
[automount]
enabled=false
mountFsTab=false
[interop]
enabled=false
appendWindowsPath=false
[user]
default=agent
CONF

apt-get update -q
apt-get install -y -q --no-install-recommends git ca-certificates curl xz-utils python3 python3-venv python3-pip build-essential openjdk-21-jre-headless procps
if [ "$(/opt/node/bin/node -v 2>/dev/null || true)" != "$NODE" ]; then
  file=$(mktemp)
  curl -fsSL -o "$file" "https://nodejs.org/dist/$NODE/node-$NODE-linux-x64.tar.xz"
  echo "$NODE_SHA  $file" | sha256sum -c --quiet
  rm -rf /opt/node && mkdir -p /opt/node && tar -xJf "$file" -C /opt/node --strip-components=1
  rm -f "$file"
fi

# A user without rights: not in sudo, no password.
id agent >/dev/null 2>&1 || useradd --create-home --shell /bin/bash agent
passwd --lock agent >/dev/null
for group in sudo admin adm docker; do gpasswd --delete agent "$group" >/dev/null 2>&1 || true; done
install -d -o agent -g agent /home/agent/projects

mkdir -p /opt/agentbox
cat > /opt/agentbox/place <<'PLACE'
#!/bin/bash
# The only program the worker calls in this box: place ACTION [PROJECT] [...]
set -euo pipefail
case "$1" in
  look)  # The version, then everything that is not as apart as it should be.
    out="@VERSION@"
    [ "$(id -u)" != 0 ] || out="$out runs-as-root"
    # /usr/lib/wsl holds the graphics driver, read only; /init and /mnt/wslg are WSL's own.
    if awk '($3=="9p" || $3=="drvfs" || $3=="virtiofs") && $2 !~ "^/(usr/lib/wsl|init$|mnt/wslg)" {found=1} END {exit !found}' /proc/mounts; then out="$out Windows-drives"; fi
    [ -z "${WSL_INTEROP:-}" ] || out="$out Windows-programs"
    if id -nG | tr ' ' '\n' | grep -qxE 'sudo|admin|docker'; then out="$out can-become-root"; fi
    echo "$out"; exit ;;
  stop) pkill -KILL -u "$(id -u)"; exit ;;
esac
[[ "$2" =~ ^[a-z0-9-]{1,60}$ ]] || { echo "not a project's name" >&2; exit 2; }
base="/home/agent/projects/$2"; action="$1"; shift 2
case "$action" in
  put)  # The files of one commit, as tar. Arguments: names of folders to keep.
    mkdir -p "$base/work"; cd "$base/work"
    names=(-false); outside=()
    for keep in "$@"; do names+=(-o -name "$keep"); outside+=(! -path "*/$keep" ! -path "*/$keep/*"); done
    find . -mindepth 1 -type d \( "${names[@]}" \) -prune -o ! -type d -print0 | xargs -0 -r rm -f
    find . -mindepth 1 -depth -type d -empty "${outside[@]}" -exec rmdir {} \;
    tar -x --no-same-owner --no-same-permissions -f - ;;
  script) mkdir -p "$base"; cat > "$base/run.sh" ;;
  run)
    cd "$base/work"
    exec env -i HOME=/home/agent USER=agent LANG=C.UTF-8 CI=1 PATH=/opt/node/bin:/usr/local/bin:/usr/bin:/bin \
      timeout --kill-after=5 "$1" /bin/bash "$base/run.sh" ;;
  drop) rm -rf "$base" ;;
  *) echo "unknown action" >&2; exit 2 ;;
esac
PLACE
sed -i "s/@VERSION@/$VERSION/" /opt/agentbox/place
chmod 755 /opt/agentbox/place
echo ready
