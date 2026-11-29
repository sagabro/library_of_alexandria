"""Move training data to another computer and trained models back, as one zip file each.

    python -m library bundle datasets     # on the computer that collected the texts
    python -m library unbundle FILE.zip   # on the other one
    python -m library bundle models       # after training, to bring the models back
"""
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

from . import config

KINDS = {"datasets": "data/datasets", "models": "models"}
STORED = {".safetensors", ".pt", ".npz", ".gz"}  # already compact; compressing only costs time
LEFT_OUT = {"checkpoint.pt", "checkpoint.tmp"}  # half-finished training


def folder() -> Path:
    return config.ROOT / "bundles"


def make(kind: str) -> Path:
    source = config.ROOT / KINDS[kind]
    files = sorted(p for p in source.rglob("*") if p.is_file() and p.name not in LEFT_OUT
                   and p.name != ".DS_Store")
    if not files:
        raise SystemExit(f"Nothing to bundle in {source}.")
    folder().mkdir(exist_ok=True)
    target = folder() / f"{kind}-{datetime.now():%Y%m%d-%H%M}.zip"
    with zipfile.ZipFile(target, "w") as archive:
        for path in files:
            method = zipfile.ZIP_STORED if path.suffix in STORED else zipfile.ZIP_DEFLATED
            archive.write(path, path.relative_to(config.ROOT).as_posix(), compress_type=method)
    print(f"Wrote {target} ({target.stat().st_size / 1e6:.0f} MB, {len(files)} files)")
    return target


def unpack(path: Path) -> None:
    """Unpack a bundle into this project. Anything it would replace is moved aside first."""
    root = config.ROOT.resolve()
    with zipfile.ZipFile(path) as archive:
        names = [name for name in archive.namelist() if not name.endswith("/")]
        allowed = [(root / place).resolve() for place in KINDS.values()]
        for name in names:
            target = (root / name).resolve()
            if ".." in name.split("/") or not any(target.is_relative_to(place) for place in allowed):
                raise SystemExit(f"{path} holds {name!r}, which is not training data or a model; nothing unpacked.")
        # The top folders it brings, such as data/datasets/greek or models/greek-plus.
        tops = sorted({"/".join(name.split("/")[:3 if name.startswith("data/") else 2]) for name in names})
        aside = folder() / f"replaced-{datetime.now():%Y%m%d-%H%M%S}"
        for top in tops:
            if (root / top).exists():
                (aside / top).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(root / top, aside / top)
                print(f"Moved the old {top} to {aside / top}")
        archive.extractall(root, names)
    print(f"Unpacked {len(names)} files: {', '.join(tops)}")
