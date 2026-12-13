#!/usr/bin/env python3
"""Read-only NVIDIA GPU log while a real Jingliu job is running."""
import argparse
import csv
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'studio'))
from performance import available_ram

FIELDS = ['timestamp', 'index', 'name', 'pstate', 'utilization.gpu',
          'utilization.memory', 'memory.used', 'memory.total', 'clocks.sm',
          'clocks.mem', 'temperature.gpu', 'power.draw', 'power.limit',
          'pcie.link.gen.current', 'pcie.link.width.current']


def performance_snapshot(smi):
    # Older drivers may not support the section. Preserve the actual result,
    # including explicit failure, without preventing the basic CSV logger.
    try:
        result = subprocess.run([smi, '-q', '-d', 'PERFORMANCE'], capture_output=True, text=True,
                                encoding='utf-8', errors='replace', timeout=15)
        return {'time_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                'returncode': result.returncode, 'stdout': result.stdout, 'stderr': result.stderr}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'time_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                'error': str(exc)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--interval', type=float, default=2)
    parser.add_argument('--seconds', type=float, default=3600)
    parser.add_argument('--performance-snapshots', action='store_true',
                        help='save read-only before/after nvidia-smi PERFORMANCE snapshots as JSON')
    args = parser.parse_args()
    if not .5 <= args.interval <= 60 or not 1 <= args.seconds <= 10800:
        parser.error('interval: 0.5–60 s; seconds: 1–10800 s')
    smi = shutil.which('nvidia-smi')
    if not smi:
        parser.error('nvidia-smi not found; run on the Windows/Linux NVIDIA rendering PC')
    # Exclusive create prevents overwriting a previous baseline.
    snapshot_path = args.output.with_suffix(args.output.suffix + '.performance.json')
    try:
        if args.performance_snapshots and snapshot_path.exists():
            raise FileExistsError(str(snapshot_path))
        with args.output.open('x', encoding='utf-8', newline='') as out:
            writer = csv.writer(out)
            writer.writerow(FIELDS + ['available_ram_mib'])
            snapshot = None
            if args.performance_snapshots:
                # Open exclusively; never clobber earlier diagnostic artifacts.
                with snapshot_path.open('x', encoding='utf-8') as evidence:
                    snapshot = {'before': performance_snapshot(smi)}
                    json.dump(snapshot, evidence, ensure_ascii=False, indent=2)
            deadline = time.monotonic() + args.seconds
            try:
                while time.monotonic() < deadline:
                    result = subprocess.run([smi, '--query-gpu='+','.join(FIELDS),
                        '--format=csv,noheader,nounits'], capture_output=True, text=True,
                        encoding='utf-8', errors='replace', timeout=15)
                    if result.returncode:
                        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
                    ram = available_ram()
                    for row in csv.reader(result.stdout.splitlines(), skipinitialspace=True):
                        if len(row) == len(FIELDS):
                            writer.writerow(row + [round(ram / 1024**2, 1) if ram is not None else 'N/A'])
                    out.flush()
                    time.sleep(min(args.interval, max(0, deadline-time.monotonic())))
            except KeyboardInterrupt:
                pass
            finally:
                if snapshot is not None:
                    snapshot['after'] = performance_snapshot(smi)
                    # This file was just exclusively created by this process.
                    snapshot_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding='utf-8')
    except (FileExistsError, RuntimeError, subprocess.TimeoutExpired) as exc:
        parser.error(str(exc))
    print(args.output)


if __name__ == '__main__':
    main()
