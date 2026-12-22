#!/usr/bin/env bash
set -euo pipefail
python3 scripts/analyze_pff_main.py --input data/raw/pff_main --output derived
