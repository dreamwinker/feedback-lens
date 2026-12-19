import csv
import json
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def read(path):
    return path.read_text(encoding="utf8").splitlines()


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def save(path, x):
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("x", encoding="utf8") as f:
        json.dump(x, f, ensure_ascii=False, indent=1, allow_nan=False)
