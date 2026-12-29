"""Generate FitFlow synthetic data: python -m fitflow_gen [--config PATH] [--out DIR]."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from fitflow_gen.config import load_config
from fitflow_gen.pipeline import build_raw_tables
from fitflow_gen.writer import write_tables

log = logging.getLogger("fitflow_gen")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config/generator.yaml"))
    parser.add_argument("--out", type=Path, default=Path("data/raw"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    cfg = load_config(args.config)
    for path in write_tables(build_raw_tables(cfg), args.out):
        log.info("wrote %s", path)


if __name__ == "__main__":
    main()
