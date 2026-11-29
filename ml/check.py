"""Is this computer ready to train? `python -m library check` prints what it finds and fails if it is not."""
import json
import platform
import shutil
import sys

from library import config

LANGUAGES = ("greek", "latin")
FILES = ("train", "val", "test", "train_plus", "plus_val")


def run() -> bool:
    import torch

    from . import train

    problems = []
    print(f"Python {platform.python_version()} on {platform.system()} {platform.machine()}")
    if sys.version_info < (3, 11):
        problems.append("Python 3.11 or newer is needed.")
    print(f"PyTorch {torch.__version__}" + (f", built for CUDA {torch.version.cuda}" if torch.version.cuda else ""))
    where = train.device()
    print(f"Training will run on {train.describe_device()}")
    if where.type == "cuda":
        major, minor = torch.cuda.get_device_capability(where)
        memory = torch.cuda.get_device_properties(where).total_memory / 1e9
        print(f"  compute capability {major}.{minor}, {memory:.0f} GB of memory")
        if f"sm_{major}{minor}" not in torch.cuda.get_arch_list():
            problems.append(f"This PyTorch has no kernels for compute capability {major}.{minor}. RTX 50-series "
                            "cards need a CUDA 12.8 or newer build: see 'Training on an NVIDIA GPU' in README.md.")
    elif where.type == "cpu":
        if shutil.which("nvidia-smi"):
            problems.append("An NVIDIA GPU is present but this PyTorch cannot use it (a CPU-only build, or a "
                            "driver older than the build needs). See 'Training on an NVIDIA GPU' in README.md.")
        else:
            print("  No GPU found: training will work but take many hours.")
    try:  # a few steps of real work catch a driver or build that cannot run kernels
        weights = torch.randn(256, 256, device=where, requires_grad=True)
        with train.autocast(where):
            loss = (weights @ weights).float().square().mean()
        loss.backward()
        assert torch.isfinite(weights.grad).all()
        print("  a test calculation ran correctly")
    except Exception as error:  # noqa: BLE001 - any failure here means training would fail too
        problems.append(f"A test calculation on {where} failed: {error}")

    for lang in LANGUAGES:
        folder = config.DATASETS / lang
        counts = {}
        for name in FILES:
            path = folder / f"{name}.jsonl"
            if path.exists():
                with open(path, encoding="utf-8") as handle:
                    counts[name] = sum(1 for _ in handle)
        if not counts:
            problems.append(f"No {lang} training data in {folder}. Unpack the datasets bundle: "
                            "python -m library unbundle bundles/<datasets file>.zip")
        else:
            print(f"{lang} data: " + ", ".join(f"{name} {count:,}" for name, count in counts.items()))
        metrics = config.MODELS / lang / "metrics.json"
        if metrics.exists():
            score = json.loads(metrics.read_text(encoding="utf-8"))["val"]["passages"]["balanced_accuracy"]
            print(f"  current {lang} model: validation balanced accuracy {score:.3f}")
    free = shutil.disk_usage(config.ROOT).free / 1e9
    print(f"{free:.0f} GB free on disk")
    if free < 6:
        problems.append("Training wants about 6 GB free (two base models and the checkpoints).")
    for problem in problems:
        print(f"PROBLEM: {problem}")
    print("Ready to train." if not problems else "Not ready yet.")
    return not problems
