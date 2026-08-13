#!/usr/bin/env python3
"""Thin CLI. All logic lives in pxrs.loaders.pcf."""

import sys

from pxrs.loaders.pcf import PCFLoader


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python -m scripts.load_pcf <PCF workbook.xlsx>", file=sys.stderr)
        return 1
    loader = PCFLoader(sys.argv[1])
    print(f"Loading {loader.source_name}...")
    print(f"  {loader.load()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
