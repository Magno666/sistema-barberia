#!/usr/bin/env bash
# Levanta la app para desarrollo. Producción: gunicorn "app:app"
set -e
cd "$(dirname "$0")"
exec .venv/bin/python app.py
