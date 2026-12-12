#!/usr/bin/env python3
"""Read-only NVIDIA GPU log while a real Jingliu job is running."""
import argparse
import csv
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--interval', type=float, default=2)
    parser.add_argument('--seconds', type=float, default=1800)
    args = parser.parse_args()
    if not .5 <= args.interval <= 60 or not 1 <= args.seconds <= 10800:
        parser.error('interval: 0.5–60 s; seconds: 1–10800 s')
    smi = shutil.which('nvidia-smi')
    if not smi:
        parser.error('nvidia-smi not found; run on the Windows/Linux NVIDIA rendering PC')
    deadline = time.monotonic() + args.seconds
    # Exclusive create prevents overwriting a previous baseline.
    try:
        with args.output.open('x', encoding='utf-8', newline='') as out:
            writer = csv.writer(out)
            writer.writerow(FIELDS + ['available_ram_mib'])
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
    except (FileExistsError, RuntimeError, subprocess.TimeoutExpired) as exc:
        parser.error(str(exc))
    print(args.output)


if __name__ == '__main__':
    main()
