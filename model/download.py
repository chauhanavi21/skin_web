"""Download pinned ESCI Parquet files and the E5 encoder."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import file_digest
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
ESCI_REVISION = "7916cdf6ab75a462e77f20ab40428a10923998d5"
E5_REVISION = "ffb93f3bd4047442299a41ebb6fa998a38507c52"
ESCI_URL = f"https://media.githubusercontent.com/media/amazon-science/esci-data/{ESCI_REVISION}/shopping_queries_dataset"
E5_URL = f"https://huggingface.co/intfloat/e5-small-v2/resolve/{E5_REVISION}"
FILES = {
    "examples.parquet": (
        f"{ESCI_URL}/shopping_queries_dataset_examples.parquet",
        51286808,
        "4a735b693b4a424a6fc67f5be6e4c811495c488bbf66d02a602d308b2744263a",
    ),
    "products.parquet": (
        f"{ESCI_URL}/shopping_queries_dataset_products.parquet",
        1108857465,
        "25124442d064d64b26f74082d6fa09438d679efc0c183cf28d19064a2b65a265",
    ),
    "model.onnx": (
        f"{E5_URL}/onnx/model_qint8_avx512_vnni.onnx",
        34118638,
        "ac5f66639a9975db4cbf37f0bc9322eb1459920cc3c8f854caef822a9a652997",
    ),
    "tokenizer.json": (
        f"{E5_URL}/tokenizer.json",
        711396,
        "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
    ),
}


def matches(path, size, checksum):
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest() == checksum


def download(name):
    url, size, checksum = FILES[name]
    download_file(DATA / name, url, size, checksum)


def download_file(target, url, size, checksum):
    name = target.name
    if matches(target, size, checksum):
        print(f"Verified {name}", flush=True)
        return

    print(f"Downloading {name} ({size / 1e6:.1f} MB)", flush=True)
    with NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as file:
        pending = Path(file.name)
        try:
            request = Request(url, headers={"User-Agent": "Bloom-Search"})
            with file, urlopen(request, timeout=90) as response:
                shutil.copyfileobj(response, file, length=1024 * 1024)
            if not matches(pending, size, checksum):
                raise ValueError(f"Downloaded {name} failed verification")
            pending.replace(target)
            print(f"Verified {name}", flush=True)
        finally:
            pending.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder-only", action="store_true", help="Fetch only the files needed to serve a trained model")
    args = parser.parse_args()
    DATA.mkdir(exist_ok=True)
    names = ("model.onnx", "tokenizer.json") if args.encoder_only else FILES
    with ThreadPoolExecutor() as pool:
        list(pool.map(download, names))
