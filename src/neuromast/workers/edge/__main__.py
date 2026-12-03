"""Run a read-only edge worker over stdio."""

import argparse
from pathlib import Path

from neuromast.adapters.stdio import serve

from .worker import load_worker


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--assets", type=Path, help="Local model and input directory for live mode")
    parser.add_argument("--corpus", type=Path, help="Local gateway export for a search worker")
    parser.add_argument("--query", help="Local search query to configure at launch")
    args = parser.parse_args()
    worker = load_worker(args.config, assets=args.assets, corpus=args.corpus, query=args.query)
    serve(worker)


if __name__ == "__main__":
    main()
