#!/bin/bash
set -euo pipefail
pkill -f 'scripts/ocr_service.py' 2>/dev/null || true
sleep 1
pkill -9 -f 'scripts/ocr_service.py' 2>/dev/null || true
echo "ocr services stopped"
