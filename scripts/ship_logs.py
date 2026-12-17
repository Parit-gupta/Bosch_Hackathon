"""Send log lines to a running LogPulse API (python -m logpulse serve). Standard library only, so it runs anywhere.

Replay files as a live stream (the demo):
  python scripts/ship_logs.py data/raw/OpenStack --rate 5000
  python scripts/ship_logs.py data/sample/OpenStack_2k.log --rate 200
Follow a growing log file like a log agent (Ctrl+C to stop):
  python scripts/ship_logs.py --follow /var/log/myapp.log
Options: --url (default http://127.0.0.1:8000), --batch lines per request, --token (or LOGPULSE_API_TOKEN),
--analyze (ask for an analysis right after the last batch instead of waiting for the next interval).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def post(url: str, path: str, payload: dict, token: str | None) -> dict:
    req = urllib.request.Request(url.rstrip("/") + path, data=json.dumps(payload).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", **({"X-API-Key": token} if token else {})})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise SystemExit(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}")
        except urllib.error.URLError as e:
            if attempt == 4:
                raise SystemExit(f"cannot reach {url}: {e.reason}. Is `python -m logpulse serve` running?")
            time.sleep(1 + attempt)
    return {}


def files_in(paths: list[str]) -> list[Path]:
    out: list[Path] = []
    for p in map(Path, paths):
        items = sorted(x for x in p.rglob("*") if x.is_file()) if p.is_dir() else [p]
        out += [x for x in items if "label" not in x.name.lower()]  # labels are for evaluation only
    return out


def replay(args) -> None:
    files = files_in(args.paths)
    if not files:
        raise SystemExit("no log files found")
    sent, t0 = 0, time.perf_counter()
    for f in files:
        with open(f, encoding="utf-8", errors="replace") as fh:
            batch: list[str] = []
            for line in fh:
                batch.append(line.rstrip("\n"))
                if len(batch) >= args.batch:
                    sent = _send(args, f.name, batch, sent, t0)
                    batch = []
            if batch:
                sent = _send(args, f.name, batch, sent, t0)
        print(f"  done {f.name}")
    print(f"sent {sent:,} lines in {time.perf_counter() - t0:.1f} s")
    if args.analyze:
        res = post(args.url, "/api/analyze", {}, args.token)
        run = res.get("run") or {}
        print(f"analysed: run {run.get('run_id')} status={run.get('status')} anomalies={run.get('anomalies')} "
              f"incidents={run.get('incidents')} in {run.get('seconds')} s")


def _send(args, source: str, batch: list[str], sent: int, t0: float) -> int:
    res = post(args.url, "/api/logs", {"source": source, "lines": batch}, args.token)
    sent += len(batch)
    if args.rate > 0:  # pace to --rate lines per second
        ahead = sent / args.rate - (time.perf_counter() - t0)
        if ahead > 0:
            time.sleep(ahead)
    if sent % (args.batch * 20) < len(batch):
        print(f"  {sent:,} lines sent ({source}); server pending={res.get('pending_lines')}")
    return sent


def follow(args) -> None:
    path = Path(args.follow)
    print(f"following {path} -> {args.url} (Ctrl+C to stop)")
    with open(path, encoding="utf-8", errors="replace") as fh:
        fh.seek(0, os.SEEK_END)
        while True:
            lines = [ln.rstrip("\n") for ln in fh.readlines()]
            if lines:
                res = post(args.url, "/api/logs", {"source": path.name, "lines": lines}, args.token)
                print(f"  +{len(lines)} lines; pending={res.get('pending_lines')}")
            time.sleep(1.0)


def main() -> int:
    p = argparse.ArgumentParser(description="Ship log lines to the LogPulse API")
    p.add_argument("paths", nargs="*", help="log files or folders to replay")
    p.add_argument("--follow", help="tail this file and send new lines every second")
    p.add_argument("--url", default=os.environ.get("LOGPULSE_URL", "http://127.0.0.1:8000"))
    p.add_argument("--batch", type=int, default=500)
    p.add_argument("--rate", type=float, default=2000, help="lines per second (0 = as fast as possible)")
    p.add_argument("--token", default=os.environ.get("LOGPULSE_API_TOKEN"))
    p.add_argument("--analyze", action="store_true", help="trigger an analysis after the last batch")
    args = p.parse_args()
    if args.follow:
        follow(args)
    elif args.paths:
        replay(args)
    else:
        p.error("give files/folders to replay, or --follow FILE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
