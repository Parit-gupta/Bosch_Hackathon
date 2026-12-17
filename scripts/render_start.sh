#!/bin/sh
# Start command for the hosted demo (Render 512 MiB free tier): run all four agents once on the committed 2k sample,
# then serve the API with the HTML UI on Render's single port (/ opens the UI when LOGPULSE_ROOT=ui).
python -m logpulse run data/sample/OpenStack_2k.log
exec python -m logpulse serve --host 0.0.0.0 --port "${PORT:-10000}" --fresh
