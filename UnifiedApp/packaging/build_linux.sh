#!/usr/bin/env bash
# 在 Ubuntu / Linux 下打包 UnifiedApp 为单文件可执行程序。
#
# 用法：
#   ./packaging/build_linux.sh [python_executable]
#
# 本脚本会自动完成：
#   1. 若未指定/未找到可用的虚拟环境，则在 UnifiedApp/.venv 下创建一个；
#   2. 自动安装 requirements.txt 里的依赖（PySide6）以及 pyinstaller；
#   3. 尽量自动安装 PySide6/Qt 运行所需的系统共享库（仅当检测到 apt-get 且
#      有 root/sudo 权限时才会执行，失败不会中断打包，只会给出提示）；
#   4. 检测中文字体，缺少时自动安装 fonts-noto-cjk 并复查；
#   5. 执行 PyInstaller 打包。
#   6. 如已安装兼容的飞书 CLI，记录其绝对路径到应用，避免桌面 PATH 选中旧版。
#   7. 构建成功后，若当前用户没有路径授权，则配置飞书根目录授权。
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/linux_build_user.sh"
ensure_linux_build_user "${SCRIPT_DIR}/build_linux.sh" "$@"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_ROOT}"

VENV_DIR="${PROJECT_ROOT}/.venv"
PYTHON_BIN="${1:-}"

log() { echo "[build_linux] $*"; }

# ----------------------------------------------------------------------
# 1. 确定使用哪个 Python，如果没有可用虚拟环境就自动创建一个
# ----------------------------------------------------------------------
if [[ -z "${PYTHON_BIN}" ]]; then
  if [[ -x "${VENV_DIR}/bin/python" ]]; then
    PYTHON_BIN="${VENV_DIR}/bin/python"
    log "使用已存在的虚拟环境：${VENV_DIR}"
  else
    SYSTEM_PYTHON="$(command -v python3 || command -v python || true)"
    if [[ -z "${SYSTEM_PYTHON}" ]]; then
      echo "未找到 python3，请先安装 Python 3.9+ 再运行本脚本。" >&2
      exit 1
    fi
    log "未找到虚拟环境，正在创建：${VENV_DIR}"
    if ! "${SYSTEM_PYTHON}" -m venv "${VENV_DIR}"; then
      echo "创建虚拟环境失败，请确认已安装 python3-venv（例如：sudo apt install python3-venv）。" >&2
      exit 1
    fi
    PYTHON_BIN="${VENV_DIR}/bin/python"
  fi
fi

if [[ ! -x "${PYTHON_BIN}" ]]; then
  echo "指定的 Python 解释器不存在或不可执行：${PYTHON_BIN}" >&2
  exit 1
fi

log "使用 Python：${PYTHON_BIN}（$(${PYTHON_BIN} --version 2>&1)）"

# ----------------------------------------------------------------------
# 2. 尽量自动安装 PySide6/Qt 运行所需的系统共享库
#    （PySide6 的 manylinux wheel 自带大部分 Qt 库，但部分发行版仍缺少
#    libEGL / libxkbcommon / libxcb 等基础共享库，缺失时窗口无法启动）
# ----------------------------------------------------------------------
install_system_deps() {
  if ! command -v apt-get >/dev/null 2>&1; then
    log "未检测到 apt-get，跳过系统依赖自动安装（如为非 Debian/Ubuntu 系统请自行安装 Qt 运行库）。"
    return 0
  fi

  local sudo_cmd=""
  if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
    if command -v sudo >/dev/null 2>&1; then
      sudo_cmd="sudo"
    else
      log "当前非 root 且未找到 sudo，跳过系统依赖自动安装。"
      return 0
    fi
  fi

  local packages=(
    libgl1
    libegl1
    libxkbcommon0
    libxkbcommon-x11-0
    libxcb-cursor0
    libxcb-icccm4
    libxcb-image0
    libxcb-keysyms1
    libxcb-randr0
    libxcb-render-util0
    libxcb-shape0
    libxcb-xinerama0
    libdbus-1-3
    libfontconfig1
  )

  log "尝试自动安装 Qt 运行所需的系统共享库（需要网络与包管理权限，失败不影响后续打包）："
  if ${sudo_cmd} apt-get update -y >/dev/null 2>&1; then
    if ${sudo_cmd} apt-get install -y "${packages[@]}" >/dev/null 2>&1; then
      log "系统依赖安装完成。"
    else
      log "警告：部分系统依赖安装失败，如运行时报 Qt 相关错误，请手动执行："
      log "  sudo apt-get install -y ${packages[*]}"
    fi
  else
    log "警告：apt-get update 失败（可能无网络或无权限），跳过系统依赖自动安装。"
  fi
}

install_system_deps

# ----------------------------------------------------------------------
# 3. 确保延迟检查绘图可使用中文字体
# ----------------------------------------------------------------------
has_chinese_font() {
  local font
  for font in \
    /usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc \
    /usr/share/fonts/truetype/wqy/wqy-microhei.ttc \
    /usr/share/fonts/truetype/wqy/wqy-zenhei.ttc; do
    if [[ -f "${font}" ]]; then
      return 0
    fi
  done
  if command -v fc-list >/dev/null 2>&1; then
    local fonts
    if fonts="$(fc-list ':lang=zh-cn' file)" && [[ -n "${fonts}" ]]; then
      return 0
    fi
  fi
  return 1
}

ensure_chinese_font() {
  if has_chinese_font; then
    log "已检测到中文字体，跳过字体安装。"
    return 0
  fi
  if ! command -v apt-get >/dev/null 2>&1; then
    log "错误：未找到中文字体且无 apt-get，请手动安装 Noto CJK 或文泉驿字体后重新打包。" >&2
    return 1
  fi

  local sudo_cmd=""
  if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
    if command -v sudo >/dev/null 2>&1; then
      sudo_cmd="sudo"
    else
      log "错误：未找到中文字体，安装需要 root 或 sudo 权限。" >&2
      return 1
    fi
  fi

  log "未检测到中文字体，正在安装 fonts-noto-cjk 和 fontconfig..."
  if ! ${sudo_cmd} apt-get update -y ||
     ! ${sudo_cmd} apt-get install -y fonts-noto-cjk fontconfig ||
     ! ${sudo_cmd} fc-cache -f; then
    log "错误：中文字体安装失败，请执行 sudo apt-get install -y fonts-noto-cjk fontconfig 后重试。" >&2
    return 1
  fi
  if ! has_chinese_font; then
    log "错误：安装后仍未检测到中文字体，请检查字体安装及 fontconfig 配置。" >&2
    return 1
  fi
  log "中文字体安装并检测通过。"
}

ensure_chinese_font

# ----------------------------------------------------------------------
# 4. 自动安装 Python 依赖（requirements.txt + pyinstaller）
# ----------------------------------------------------------------------
log "升级 pip 并安装 Python 依赖（requirements.txt + pyinstaller）..."
"${PYTHON_BIN}" -m pip install --upgrade pip
"${PYTHON_BIN}" -m pip install -r "${PROJECT_ROOT}/requirements.txt"
"${PYTHON_BIN}" -m pip install pyinstaller

# ----------------------------------------------------------------------
# 5. 执行打包
# ----------------------------------------------------------------------
CLI_MANIFEST_DIR=""
cleanup_cli_manifest() {
  if [[ -n "${CLI_MANIFEST_DIR}" ]]; then
    rm -f -- "${CLI_MANIFEST_DIR}/mining-lark-cli-path.txt"
    rmdir -- "${CLI_MANIFEST_DIR}"
  fi
}
trap cleanup_cli_manifest EXIT

if [[ -n "${MINING_LARK_CLI:-}" ]] || command -v lark-cli >/dev/null 2>&1 ||
   [[ -x "${HOME}/.npm-global/bin/lark-cli" ]] || [[ -x "${HOME}/.local/bin/lark-cli" ]]; then
  if ! CLI_PATH="$("${PYTHON_BIN}" -m unified_app.lark_cli)"; then
    log "错误：飞书 CLI 不可用或版本过旧；请用当前普通用户执行 lark-cli update，确认版本 >=1.0.99 后重新打包。" >&2
    exit 1
  fi
  CLI_MANIFEST_DIR="$(mktemp -d)"
  printf '%s\n' "${CLI_PATH}" > "${CLI_MANIFEST_DIR}/mining-lark-cli-path.txt"
  export UNIFIED_LARK_CLI_MANIFEST="${CLI_MANIFEST_DIR}/mining-lark-cli-path.txt"
  log "飞书 CLI 已验证并固定到打包应用：${CLI_PATH}"
else
  unset UNIFIED_LARK_CLI_MANIFEST
  log "警告：未找到飞书 CLI，本次应用仍可打包；飞书功能需安装 1.0.99 或更新版本后重新打包。"
fi

log "开始执行 PyInstaller 打包..."
"${PYTHON_BIN}" -m PyInstaller --noconfirm --clean "${PROJECT_ROOT}/packaging/UnifiedApp.spec"

EXE_PATH="${PROJECT_ROOT}/dist/UnifiedMiningApp"
if [[ ! -f "${EXE_PATH}" ]]; then
  echo "PyInstaller finished but binary was not found: ${EXE_PATH}" >&2
  exit 1
fi
chmod +x "${EXE_PATH}"

log "安装应用图标和 Ubuntu 启动入口..."
"${PYTHON_BIN}" "${PROJECT_ROOT}/packaging/install_linux_launcher.py" "${EXE_PATH}"

log "检查当前用户的飞书远程路径授权..."
"${PYTHON_BIN}" -m unified_app.build_remote_paths

echo ""
echo "可执行文件已生成："
echo "${EXE_PATH}"
echo ""
echo "首次运行时，若无法自动定位 J6B_UnifiedMining / MMT_UnifiedMining / CompareKPI_United，"
echo "请在应用内“设置 -> 环境设置”中手动指定这三个工程所在的仓库根目录，以及各自使用的 Python 解释器。"
