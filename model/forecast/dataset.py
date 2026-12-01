"""Download and verify the public FreshRetailNet history."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from model.download import DATA, download_file


REVISION = "c374e85975c82816c495acfa904cc55ab14a47d3"
DATASET_URL = f"https://huggingface.co/datasets/Dingdong-Inc/FreshRetailNet-50K/resolve/{REVISION}/data"
FORECAST_DATA = DATA / "forecast"
FILES = {
    "train.parquet": (106436287, "6706832db892bbae4969c19d87e07975d2543d2ba7d7d4756360654785de5a3d"),
    "eval.parquet": (8440124, "1b118840664280c6b88bffc84c80ee1f54c05d911e354b7599e5da10995e960e"),
}


def download(data_dir):
    data_dir.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [pool.submit(download_file, data_dir / name, f"{DATASET_URL}/{name}", size, checksum)
                 for name, (size, checksum) in FILES.items()]
        for task in tasks:
            task.result()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=FORECAST_DATA)
    download(parser.parse_args().data_dir)
