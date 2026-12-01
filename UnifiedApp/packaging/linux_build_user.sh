#!/usr/bin/env bash
# Source before touching the repository, venv, or user-specific configuration.
ensure_linux_build_user() {
  if [[ "$(id -u)" != "0" ]]; then
    return 0
  fi
  if [[ -z "${SUDO_USER:-}" ]] || [[ "${SUDO_USER}" == "root" ]] ||
     ! id "${SUDO_USER}" >/dev/null 2>&1; then
    echo '请用普通用户运行 bash 脚本；系统依赖安装时会单独请求 sudo。' >&2
    exit 1
  fi
  echo "检测到 sudo，切回 ${SUDO_USER} 打包，使用该用户的飞书配置和桌面入口。"
  # Explicit CLI paths are user options; do not copy root's HOME or credentials.
  if [[ -n "${MINING_LARK_CLI:-}" ]]; then
    exec sudo -H -u "${SUDO_USER}" -- env "MINING_LARK_CLI=${MINING_LARK_CLI}" bash "$@"
  fi
  exec sudo -H -u "${SUDO_USER}" -- bash "$@"
}
