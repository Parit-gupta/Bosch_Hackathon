"""Fetch log data. Pure Python, safe to re-run (existing files are kept unless --force).

  python scripts/get_data.py            # LogHub 2k samples -> data/sample/ and data/unseen/ (already in the repo)
  python scripts/get_data.py --full     # + full OpenStack (OpenStack.tar.gz, 5.4 MB, Zenodo) -> data/raw/OpenStack/
  python scripts/get_data.py --hdfs100k # + HDFS 100k with block labels (loglizer, ~39 MB) -> data/raw/HDFS_100k/

Sources: https://github.com/logpai/loghub (2k samples) and https://zenodo.org/records/8196385 (full sets).
"""
from __future__ import annotations

import argparse
import csv
import shutil
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOGHUB = "https://raw.githubusercontent.com/logpai/loghub/master"
SAMPLE = ["OpenStack", "HDFS", "BGL"]  # develop on these
UNSEEN = ["Android", "Apache", "Hadoop", "HealthApp", "HPC", "Linux", "Mac", "OpenSSH", "Proxifier", "Spark",
          "Thunderbird", "Windows", "Zookeeper"]  # never tune on these: hidden-test proxy only
OPENSTACK_FULL = "https://zenodo.org/records/8196385/files/OpenStack.tar.gz?download=1"
LOGLIZER = "https://raw.githubusercontent.com/logpai/loglizer/master/data/HDFS"
HDFS100K = ["HDFS_100k.log_structured.csv", "anomaly_label.csv"]  # 20.8 MB + 18.1 MB
HEADERS = {"User-Agent": "logpulse-data-fetch"}


def build_hdfs100k(src: Path, target: Path) -> None:
    """loglizer ships HDFS 100k pre-parsed; rebuild the raw lines (Date Time Pid Level Component: Content) so our own
    parser does the work. EventId/EventTemplate (the parsing answer) are never used. Labels go next to the log for
    `eval` (the reader skips files with "label" in the name)."""
    target.mkdir(parents=True, exist_ok=True)
    with open(src / HDFS100K[0], encoding="utf-8", newline="") as f, \
            open(target / "HDFS_100k.log", "w", encoding="utf-8", newline="\n") as out:
        for r in csv.DictReader(f):
            out.write(f"{r['Date'].zfill(6)} {r['Time'].zfill(6)} {r['Pid']} {r['Level']} {r['Component']}: "
                      f"{r['Content']}\n")
    shutil.copyfile(src / HDFS100K[1], target / "anomaly_label.csv")
    print(f"built  {(target / 'HDFS_100k.log').relative_to(ROOT)} + anomaly_label.csv")


def fetch(url: str, dest: Path, force: bool = False) -> bool:
    if dest.exists() and not force:
        print(f"keep   {dest.relative_to(ROOT)} ({dest.stat().st_size:,} bytes)")
        return True
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=60) as r, \
                open(part, "wb") as f:
            while chunk := r.read(1 << 16):
                f.write(chunk)
        part.replace(dest)
        print(f"got    {dest.relative_to(ROOT)} ({dest.stat().st_size:,} bytes)")
        return True
    except Exception as e:  # keep going; report at the end
        part.unlink(missing_ok=True)
        print(f"FAILED {url}: {e}", file=sys.stderr)
        return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--full", action="store_true", help="also fetch the full OpenStack dataset into data/raw/")
    ap.add_argument("--hdfs100k", action="store_true", help="also fetch HDFS 100k + block labels (~39 MB, loglizer)")
    ap.add_argument("--force", action="store_true", help="download again even if the file exists")
    args = ap.parse_args()
    ok = True
    for name in SAMPLE:
        for suffix in ("_2k.log", "_2k.log_structured.csv", "_2k.log_templates.csv"):
            ok &= fetch(f"{LOGHUB}/{name}/{name}{suffix}", ROOT / "data" / "sample" / f"{name}{suffix}", args.force)
    for name in UNSEEN:
        ok &= fetch(f"{LOGHUB}/{name}/{name}_2k.log", ROOT / "data" / "unseen" / f"{name}_2k.log", args.force)
    if args.full:
        archive = ROOT / "data" / "raw" / "OpenStack.tar.gz"
        if fetch(OPENSTACK_FULL, archive, args.force):
            target = ROOT / "data" / "raw" / "OpenStack"
            target.mkdir(parents=True, exist_ok=True)
            with tarfile.open(archive) as tar:
                tar.extractall(target, filter="data")  # refuses absolute paths and links outside target
            print(f"extracted into {target.relative_to(ROOT)}")
        else:
            ok = False
    if args.hdfs100k:
        src = ROOT / "data" / "raw" / "HDFS_100k_src"
        if all([fetch(f"{LOGLIZER}/{n}", src / n, args.force) for n in HDFS100K]):
            build_hdfs100k(src, ROOT / "data" / "raw" / "HDFS_100k")
        else:
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
