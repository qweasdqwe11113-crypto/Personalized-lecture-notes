#!/usr/bin/env bash
# 从源码启动网页服务（开发用）：补齐数据库结构后运行 server/app.py。日常使用请装桌面客户端。
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ! -x .venv/bin/python ]] || ! .venv/bin/python -c 'import flask, waitress, psycopg, dotenv, docx, pypdf, PIL, pypdfium2, pptx' >/dev/null 2>&1; then
  echo '请先按 README.md 安装完整 requirements.txt 依赖。'
  exit 1
fi
if [[ ! -f .env ]]; then
  echo '请复制 .env.example 为 .env 并填写服务地址和模型名称；无鉴权服务可留空密钥。'
  exit 1
fi
.venv/bin/python server/init_db.py
exec .venv/bin/python server/app.py
