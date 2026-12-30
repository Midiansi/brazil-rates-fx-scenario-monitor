"""Reproduce the 30 December 2026 year-end publication from frozen inputs (offline)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.yearend import build_yearend


def main():
    read = lambda name: json.loads((ROOT / 'research' / name).read_text(encoding='utf-8'))
    report = build_yearend(
        read('thesis_snapshot_2026-12-30.json'),
        read('fiscal_2026-12-05.json'),
        read('copom_2026-11-05.json'),
    )
    path = ROOT / 'research' / 'yearend_2026-12-30.json'
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(path)


if __name__ == '__main__':
    main()
