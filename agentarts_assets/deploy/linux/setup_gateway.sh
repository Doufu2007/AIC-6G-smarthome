#!/usr/bin/env bash
# Safe, idempotent Ubuntu 24.04 setup helper for the SenseHome software-demo & MCP gateway.
# Covers Steps 4-5 of docs/华为云真实联调操作指南.md without touching secrets or Home Assistant.
set -euo pipefail

REPO_DIR="/opt/sensehome/repo"
ENV_FILE="/etc/sensehome/gateway.env"
SERVICE_FILE="/etc/systemd/system/sensehome-gateway.service"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run with sudo: sudo bash $0" >&2
  exit 1
fi

if [[ ! -f "${REPO_DIR}/src/SenseHome-6G/v11/web_demo.py" ]]; then
  echo "Expected repository at ${REPO_DIR}. Clone main branch first:" >&2
  echo "  git clone --branch main --single-branch https://github.com/Doufu2007/AIC-6G-smarthome.git ${REPO_DIR}" >&2
  exit 1
fi

if ! id -u sensehome >/dev/null 2>&1; then
  useradd --system --user-group --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin sensehome
fi

install -d -o root -g sensehome -m 0750 /etc/sensehome
if [[ ! -f "${ENV_FILE}" ]]; then
  install -o root -g sensehome -m 0640 \
    "${REPO_DIR}/agentarts_assets/deploy/linux/gateway.env.example" \
    "${ENV_FILE}"
  echo "Created ${ENV_FILE} from template (mode 0640, root:sensehome)."
else
  echo "Preserved existing ${ENV_FILE} without overwriting secrets."
fi

install -o root -g root -m 0644 \
  "${REPO_DIR}/agentarts_assets/deploy/linux/sensehome-gateway.service" \
  "${SERVICE_FILE}"

systemd-analyze verify "${SERVICE_FILE}"
systemctl daemon-reload

echo ""
echo "Setup complete. Next steps:"
echo "  1. Generate two distinct random keys (run twice, store in your password manager):"
echo "     python3 -c 'import secrets; print(secrets.token_urlsafe(32))'"
echo "  2. Edit ${ENV_FILE} and fill SENSEHOME_OPERATOR_KEY and SENSEHOME_TOOL_KEY:"
echo "     sudoedit ${ENV_FILE}"
echo "  3. Start and verify the gateway:"
echo "     sudo systemctl enable --now sensehome-gateway.service"
echo "     curl --fail http://127.0.0.1:8765/healthz"
