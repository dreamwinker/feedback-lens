"""重建返修前 660 文件到新目录。拒绝覆盖，按 before.json 逐文件核验。"""

import sys
from pathlib import Path

from common import load
from repair_audit import digest


def restore(dest):
    root = Path("docs/acceptance/evidence/a5-repair")
    before = load(root / "before.json")
    dest.mkdir(parents=True, exist_ok=False)
    for name, sha in before.items():
        rel = Path(name)
        if rel.anchor or ".." in rel.parts:
            raise ValueError(name)
        original = root / "original" / rel
        src = original if original.is_file() else rel
        if digest(src) != sha:
            raise ValueError(f"文件指纹不符 {name}")
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as f:
            f.write(src.read_bytes())
    print(len(before), "files restored")


if __name__ == "__main__":
    restore(Path(sys.argv[1]))
