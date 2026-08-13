#!/usr/bin/env python3
"""Projects the onet_raw staging schema into the graph.

Run scripts/load_onet.sh first to populate staging.
"""

import logging
import sys

from pxrs.loaders.onet import ONETLoader

logging.basicConfig(level=logging.INFO, format="%(message)s")


def main() -> int:
    loader = ONETLoader()
    print(f"Loading {loader.source_name} ({loader.licence})")
    print(f"  {loader.load()}")

    from pxrs.loaders.anchor_sources import register

    print(f"  anchor sources linked: {register()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
