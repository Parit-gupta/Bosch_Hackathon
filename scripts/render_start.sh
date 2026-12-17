#!/bin/sh
# Start command for the hosted demo (Render): fetch the full OpenStack logs, run all four agents once, then serve the
# API with the HTML UI on Render's single port (/ opens the UI when LOGPULSE_ROOT=ui).
# Falls back to the committed 2k sample if the download or the full run fails (e.g. a small free-tier instance).
python scripts/get_data.py --full > /tmp/get_data.log 2>&1
python -m logpulse run data/raw/OpenStack || python -m logpulse run data/sample/OpenStack_2k.log
exec python -m logpulse serve --host 0.0.0.0 --port "${PORT:-10000}" --fresh
