#!/usr/bin/env bash
# sanjiu-jenkins-cli 一键安装脚本
# 用法:
#   bash setup.sh              # 交互式安装（引导配置）
#   bash setup.sh --skip-auth  # 跳过认证配置（已配置过时）
set -euo pipefail

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
CYAN='\033[0;36m'
BOLD='\033[1m'
NC='\033[0m'

info()  { echo -e "${GREEN}✓${NC} $1"; }
warn()  { echo -e "${YELLOW}⚠${NC} $1"; }
error() { echo -e "${RED}✗${NC} $1"; }
step()  { echo -e "\n${CYAN}${BOLD}$1${NC}"; }

SKIP_AUTH=false
[[ "${1:-}" == "--skip-auth" ]] && SKIP_AUTH=true

# 脚本所在目录（支持 git clone 后直接 bash setup.sh）
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_FILE="$HOME/.jenkins-cli"
SKILL_NAME="yw-cicd"
SKILL_SOURCE="$REPO_DIR/skill/SKILL.md"

echo
echo -e "${BOLD}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BOLD}  Jenkins CI/CD CLI — 一键安装${NC}"
echo -e "${BOLD}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"

# ── Step 1: 检查 Python ──────────────────────────────────────────
step "【1/4】检查 Python 环境"

if ! command -v python3 &>/dev/null; then
    error "未找到 python3，请先安装 Python 3.11+"
    echo "  macOS:  brew install python@3.11"
    echo "  Ubuntu: sudo apt install python3.11"
    exit 1
fi

PY_VERSION=$(python3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
PY_MAJOR=$(echo "$PY_VERSION" | cut -d. -f1)
PY_MINOR=$(echo "$PY_VERSION" | cut -d. -f2)

if [[ "$PY_MAJOR" -lt 3 ]] || [[ "$PY_MAJOR" -eq 3 && "$PY_MINOR" -lt 11 ]]; then
    error "Python $PY_VERSION 版本过低，需要 3.11+"
    exit 1
fi
info "Python $PY_VERSION"

# ── Step 2: 安装 CLI ─────────────────────────────────────────────
step "【2/4】安装 yw-cicd CLI"

cd "$REPO_DIR"
pip install -e . -q 2>&1 | tail -1 || pip install . -q 2>&1 | tail -1

if command -v yw-cicd &>/dev/null; then
    info "CLI 已安装: $(which yw-cicd) ($(yw-cicd --version 2>&1 | tail -1))"
else
    error "CLI 安装失败"
    echo "  尝试手动安装: pip install -e ."
    exit 1
fi

# ── Step 3: 配置认证 ─────────────────────────────────────────────
step "【3/4】配置 Jenkins 认证"

if [[ "$SKIP_AUTH" == "true" ]]; then
    if [[ -f "$CONFIG_FILE" ]] && yw-cicd auth &>/dev/null; then
        info "已有有效配置，跳过"
    else
        warn "跳过认证配置（使用 --skip-auth），请稍后手动配置 $CONFIG_FILE"
    fi
elif [[ -f "$CONFIG_FILE" ]]; then
    info "发现配置文件: $CONFIG_FILE"
    if yw-cicd auth &>/dev/null; then
        FULL_NAME=$(yw-cicd auth 2>/dev/null | python3 -c "import sys,json; print(json.load(sys.stdin).get('fullName',''))" 2>/dev/null || echo "")
        info "认证有效 (${FULL_NAME})"
    else
        warn "配置文件存在但认证失败，重新配置..."
        rm -f "$CONFIG_FILE"
    fi
fi

if [[ "$SKIP_AUTH" == "false" && ! -f "$CONFIG_FILE" ]]; then
    echo
    echo -e "  需要配置 Jenkins 连接信息。"
    echo
    read -rp "  Jenkins URL (如 https://jenkins.example.com): " jenkins_url
    echo
    echo -e "  ${YELLOW}请在浏览器打开${NC}: ${jenkins_url%/}/me/configure"
    echo -e "  → 找到 ${BOLD}API Token${NC} → 点击 ${BOLD}Add new Token${NC} → 复制"
    echo
    read -rp "  用户名: " jenkins_user
    read -rp "  API Token: " jenkins_token

    if [[ -z "$jenkins_url" || -z "$jenkins_user" || -z "$jenkins_token" ]]; then
        error "URL、用户名、Token 均不能为空"
        exit 1
    fi

    cat > "$CONFIG_FILE" << EOF
JENKINS_URL=${jenkins_url%/}
JENKINS_USER=${jenkins_user}
JENKINS_TOKEN=${jenkins_token}
EOF
    chmod 600 "$CONFIG_FILE"
    info "配置已写入 $CONFIG_FILE (权限 600)"

    if yw-cicd auth &>/dev/null; then
        FULL_NAME=$(yw-cicd auth 2>/dev/null | python3 -c "import sys,json; print(json.load(sys.stdin).get('fullName',''))" 2>/dev/null || echo "")
        info "认证成功！欢迎, ${FULL_NAME:-$jenkins_user}"
    else
        error "认证失败，请检查 URL / 用户名 / Token"
        echo "  配置文件: $CONFIG_FILE (可手动编辑)"
        exit 1
    fi
fi

# ── Step 4: 自动检测并注册 AI Skill ──────────────────────────────
step "【4/4】检测 AI 工具 & 注册 Skill"

INSTALLED_SKILLS=0

install_skill() {
    local tool_name="$1"
    local skill_dir="$2"
    local target="$skill_dir/$SKILL_NAME/SKILL.md"

    if [[ ! -f "$SKILL_SOURCE" ]]; then
        warn "Skill 源文件不存在: $SKILL_SOURCE，跳过 $tool_name"
        return
    fi

    mkdir -p "$skill_dir/$SKILL_NAME"

    # 检查是否已安装且内容相同
    if [[ -f "$target" ]] && diff -q "$SKILL_SOURCE" "$target" &>/dev/null; then
        info "$tool_name Skill 已是最新"
    else
        cp "$SKILL_SOURCE" "$target"
        info "$tool_name Skill 已安装 → $target"
    fi
    INSTALLED_SKILLS=$((INSTALLED_SKILLS + 1))
}

# Claude Code
if command -v claude &>/dev/null; then
    CLAUDE_VER=$(claude --version 2>/dev/null || echo "unknown")
    info "检测到 Claude Code ($CLAUDE_VER)"
    install_skill "Claude Code" "$HOME/.claude/skills"
else
    echo -e "  ${YELLOW}·${NC} Claude Code 未安装 — 跳过"
fi

# Codex CLI
if command -v codex &>/dev/null; then
    CODEX_VER=$(codex --version 2>/dev/null || echo "unknown")
    info "检测到 Codex CLI ($CODEX_VER)"
    install_skill "Codex CLI" "$HOME/.codex/skills"
else
    echo -e "  ${YELLOW}·${NC} Codex CLI 未安装 — 跳过"
fi

if [[ $INSTALLED_SKILLS -eq 0 ]]; then
    warn "未检测到 AI 编程工具（不影响 CLI 使用）"
    echo "  安装 Claude Code: npm install -g @anthropic-ai/claude-code"
    echo "  安装 Codex CLI:   npm install -g @openai/codex"
fi

# ── 完成 ─────────────────────────────────────────────────────────
echo
echo -e "${BOLD}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${GREEN}${BOLD}  ✅ 安装完成！${NC}"
echo -e "${BOLD}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo
echo -e "  ${BOLD}常用命令:${NC}"
echo "    yw-cicd list              # 列出所有任务"
echo "    yw-cicd list <关键词>      # 搜索任务"
echo "    yw-cicd info <任务名>      # 查看构建参数"
echo "    yw-cicd build <任务> K=V   # 触发构建"
echo "    yw-cicd status <任务>      # 最近构建状态"
echo "    yw-cicd history <任务>     # 构建历史"
echo "    yw-cicd log <任务> <构建号> # 查看日志"
echo
echo -e "  ${BOLD}更多用法:${NC} yw-cicd --help"
if [[ $INSTALLED_SKILLS -gt 0 ]]; then
    echo
    echo -e "  ${BOLD}AI 对话操作:${NC}"
    echo "    直接对 Claude/Codex 说 \"部署 xxx 到 test\" 即可 🚀"
fi
echo
