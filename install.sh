#!/usr/bin/env bash
set -euo pipefail
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [[ "$(uname -s)" != Linux ]]; then
  echo '此安装器面向 Ubuntu/Linux；其他系统请按 README 安装。' >&2
  exit 1
fi
for candidate in "${OPEN_MEDIAKIT_INSTALL_PYTHON:-}" python python3; do
  if [[ -n "$candidate" ]] && command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; raise SystemExit(sys.version_info < (3, 10))' 2>/dev/null; then
    exec "$candidate" "$project_dir/scripts/install.py" "$@"
  fi
done
case " $* " in
  *' --help '*|*' -h '*|*' --plan '*)
    echo '需要 Python 3.10+ 执行安装向导；运行环境会自动选择 Python 3.11–3.14。'
    echo '用法：sudo bash install.sh [--plan] [--yes] [--network auto|china|global]'
    exit 0 ;;
esac
if [[ "$EUID" -ne 0 ]] || ! command -v apt-get >/dev/null 2>&1; then
  echo '请在 Ubuntu 上运行 sudo bash install.sh，或先安装 Python 3.10+。' >&2
  exit 1
fi
if [[ " $* " != *' --yes '* ]]; then
  read -r -p '未找到 Python；先通过系统软件源安装 Python 和 pip？[Y/n] ' answer
  [[ "$answer" != n && "$answer" != N ]] || exit 1
fi
apt-get -o Acquire::Retries=3 update
DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=3 install -y python3 python3-pip python3-venv ca-certificates
exec python3 "$project_dir/scripts/install.py" "$@"
