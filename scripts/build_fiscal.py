"""Reproduce the 5 December (pre-Copom) publication from frozen inputs (offline)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.fiscal import build_fiscal


def main():
    read = lambda name: json.loads((ROOT / 'research' / name).read_text())
    report = build_fiscal(read('thesis_snapshot_2026-12-05.json'), read('copom_2026-11-05.json'))
    path = ROOT / 'research/fiscal_2026-12-05.json'
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print(path)


if __name__ == '__main__':
    main()
