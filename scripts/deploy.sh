#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: scripts/deploy.sh [--target USER@HOST] [--jump USER@HOST | --direct] [--dry-run]

Fetch upstream main, deploy the RealSense/ROS2 profile, and restart the service.
Defaults: target ysc@192.168.1.103; jump ysc@192.168.2.1; state interface eth0.
The wide-angle camera uses 192.168.1.120. SSH and sudo may ask for passwords.
EOF
}

target=ysc@192.168.1.103
route=(--jump ysc@192.168.2.1)
ssh_route=(-o ConnectTimeout=30 -J ysc@192.168.2.1)
dry_run=false
while (($#)); do
    case "$1" in
        --target|--jump)
            if (($# < 2)) || [[ "$2" == --* ]]; then
                echo "Missing value for $1" >&2
                exit 2
            fi
            if [[ "$1" == --target ]]; then
                target=$2
            else
                route=(--jump "$2")
                ssh_route=(-o ConnectTimeout=30 -J "$2")
            fi
            shift 2
            ;;
        --direct)
            route=(--direct)
            ssh_route=(-o ConnectTimeout=30)
            shift
            ;;
        --dry-run)
            dry_run=true
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

work_dir=
ssh_bin=

cleanup() {
    local exit_code=$? running_commit=unknown
    trap - EXIT

    if ! $dry_run; then
        # Reuse only an established connection; reporting must not prompt for login.
        if [[ -n "$work_dir" && -n "$ssh_bin" ]] &&
            "$ssh_bin" -o "ControlPath=$work_dir/ssh-%C" "${ssh_route[@]}" \
                -O check "$target" >/dev/null 2>&1; then
            running_commit=$("$ssh_bin" -o "ControlPath=$work_dir/ssh-%C" \
                -o ControlMaster=no -o BatchMode=yes -o ConnectTimeout=5 \
                "${ssh_route[@]}" "$target" 'python3 -' 2>/dev/null <<'PY'
import re
import signal
import sys
from urllib.request import ProxyHandler, build_opener

signal.signal(signal.SIGALRM, lambda *_: sys.exit(1))
signal.alarm(5)
with build_opener(ProxyHandler({})).open('http://127.0.0.1:8080/api/status', timeout=3) as response:
    commit = response.headers.get('X-Lite3-Source-Commit', '')
print(commit[:6] if re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', commit) else 'unknown')
PY
) || running_commit=unknown
            [[ "$running_commit" =~ ^[0-9a-f]{6}$ ]] || running_commit=unknown
        fi

        if ((exit_code == 0)); then
            printf '\n✅ Deployment succeeded.\n'
        else
            printf '\n❌ Deployment failed (exit %s).\n' "$exit_code" >&2
        fi
        printf 'Running dev-server commit: %s\n' "$running_commit"
        printf '\nIf you are using a Hotspot with USB connection, create an SSH tunnel first:\n  '
        printf 'lite3-launcher view %q ' "$target"
        printf '%q ' "${route[@]}"
        printf '%s\n' '--existing-only --url-only --local-port 18080'
        printf 'Connect to http://127.0.0.1:18080 while the tunnel remains open.\n'
    fi

    if [[ -n "$work_dir" && -n "$ssh_bin" ]]; then
        "$ssh_bin" -o "ControlPath=$work_dir/ssh-%C" "${ssh_route[@]}" \
            -O exit "$target" >/dev/null 2>&1 || true
    fi
    if [[ -n "$work_dir" ]]; then
        rm -rf "$work_dir" || true
    fi
    exit "$exit_code"
}
trap cleanup EXIT

# OpenSSH's Unix-domain socket path has a small length limit on macOS.
work_dir=$(mktemp -d /tmp/lite3-deploy.XXXXXXXX)
ssh_bin=$(command -v ssh)
scp_bin=$(command -v scp)
export LITE3_DEPLOY_SSH_BIN="$ssh_bin" LITE3_DEPLOY_SCP_BIN="$scp_bin" LITE3_DEPLOY_WORK_DIR="$work_dir"

mkdir "$work_dir/bin"
cat > "$work_dir/bin/ssh" <<'EOF'
#!/usr/bin/env bash
exec "$LITE3_DEPLOY_SSH_BIN" -o ControlMaster=auto -o ControlPersist=60 \
    -o "ControlPath=$LITE3_DEPLOY_WORK_DIR/ssh-%C" "$@"
EOF
cat > "$work_dir/bin/scp" <<'EOF'
#!/usr/bin/env bash
exec "$LITE3_DEPLOY_SCP_BIN" -o ControlMaster=auto -o ControlPersist=60 \
    -o "ControlPath=$LITE3_DEPLOY_WORK_DIR/ssh-%C" "$@"
EOF
chmod +x "$work_dir/bin/ssh" "$work_dir/bin/scp"
export PATH="$work_dir/bin:$PATH"

repository=${LITE3_DEV_SERVER_REPOSITORY:-https://github.com/zmjlucas/lite3-dev-server.git}
git clone --quiet --depth 1 --branch main -- "$repository" "$work_dir/source"
launcher="$work_dir/source/src/launcher.py"
echo "Upstream revision: $(git -C "$work_dir/source" rev-parse HEAD)"

deploy=(python3 -B "$launcher" deploy "$target" "${route[@]}" --backend realsense
        --wide-angle-host 192.168.1.120 --env dist --control-mode hardware
        --dog-host 192.168.1.120 --dog-state-port 43897 --dog-state-interface eth0)
restart=(python3 -B "$launcher" service restart "$target" "${route[@]}")

if $dry_run; then
    "${deploy[@]}" --dry-run
    "${restart[@]}" --dry-run
    exit 0
fi

check_idle() {
    ssh "${ssh_route[@]}" "$target" 'python3 -' <<'PY'
import json
import sys
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

try:
    with build_opener(ProxyHandler({})).open('http://127.0.0.1:8080/api/status', timeout=3) as response:
        status = json.load(response)
except URLError as error:
    if isinstance(error.reason, ConnectionRefusedError):
        print('No dev-server is listening on port 8080.')
        sys.exit(0)
    raise

arm = status.get('arm') or {}
arm_operations = (arm.get('hardware_operation') or {}, arm.get('operation') or {})
if (status.get('lease_active') is not False or status.get('dog', {}).get('phase') != 'disarmed'
        or any(operation.get('phase') in ('preflight', 'moving', 'stopping') for operation in arm_operations)):
    sys.exit('Deployment stopped: robot control is active or not disarmed.')
print('Robot control is idle.')
PY
}

check_idle
ssh "${ssh_route[@]}" "$target" 'bash -s' <<'SH'
set -euo pipefail
paths=()
[[ -d "$HOME/lite3-dev-server" ]] && paths+=("${HOME#/}/lite3-dev-server")
[[ -f /etc/systemd/system/lite3-dev-server.service ]] && paths+=(etc/systemd/system/lite3-dev-server.service)
[[ -d /etc/systemd/system/lite3-dev-server.service.d ]] && paths+=(etc/systemd/system/lite3-dev-server.service.d)
[[ -d "$HOME/lite3-camera-server" ]] && paths+=("${HOME#/}/lite3-camera-server")
[[ -f /etc/systemd/system/lite3-camera-server.service ]] && paths+=(etc/systemd/system/lite3-camera-server.service)
[[ -d /etc/systemd/system/lite3-camera-server.service.d ]] && paths+=(etc/systemd/system/lite3-camera-server.service.d)
if ((${#paths[@]})); then
    umask 077
    backup=$(mktemp "$HOME/lite3-dev-server-backup-XXXXXXXX.tar.gz")
    if ! tar -czf "$backup" -C / "${paths[@]}"; then
        rm -f "$backup"
        exit 1
    fi
    echo "Previous deployment saved to $backup"
fi
SH

"${deploy[@]}" | tee "$work_dir/deploy.log"
build=$(sed -n 's/^Deployed build: \(sha256:[0-9a-f]*\)$/\1/p' "$work_dir/deploy.log" | tail -n 1)
if [[ ! "$build" =~ ^sha256:[0-9a-f]{64}$ ]]; then
    echo 'Could not identify the deployed build; the service was not restarted.' >&2
    exit 1
fi
check_idle
legacy_state=$(ssh "${ssh_route[@]}" "$target" \
    'systemctl show --property=ActiveState --value lite3-camera-server.service 2>/dev/null || true')
case "$legacy_state" in
    active|activating|deactivating|reloading)
        echo 'Stopping the legacy camera service before starting the dev-server.'
        ssh -tt "${ssh_route[@]}" "$target" 'sudo -v && sudo -n systemctl stop lite3-camera-server.service'
        ;;
    inactive|failed) ;;
    *)
        echo "Cannot determine the legacy camera service state: $legacy_state" >&2
        exit 1
        ;;
esac
"${restart[@]}" --expect-build "$build"
