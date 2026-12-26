#!/usr/bin/env bash
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

DEPLOYMENT_ID="AKfycbw2yI8Rb6X3i1MeOFxjp73-K50Uv7pvXDAXtysWipIVbjWKZSQZqHDrfxJyyxD6_Kre"
DESC="${1:-Update $(date '+%Y-%m-%d %H:%M:%S')}"

echo "1/2 推送程式碼到 Google Apps Script..."
clasp push

echo "2/2 更新既有部署 ($DEPLOYMENT_ID)..."
clasp deploy -i "$DEPLOYMENT_ID" -d "$DESC"

echo "完成！已推送並更新部署：$DESC"
