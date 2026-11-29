"""Fine-tune GreBerta / LaBerta on an NVIDIA GPU (CUDA), an Apple GPU, or the processor.
Safe to interrupt and re-run: training resumes from its last checkpoint."""
import contextlib
import functools
import hashlib
import json
import math
import os
import random
import shutil
import subprocess
import sys
import time

import numpy as np
import torch
from transformers import AutoModelForSequenceClassification, AutoTokenizer

from library import config

from . import dataset, evaluate

MAX_TOKENS = 256
LEARNING_RATE = 2e-5
SAVE_EVERY = 250
SEED = 270


@functools.cache
def device() -> torch.device:
    """An NVIDIA GPU, else an Apple GPU, else the processor."""
    if torch.cuda.is_available():
        torch.backends.cuda.matmul.allow_tf32 = True  # faster float32 maths on RTX cards
        torch.backends.cudnn.allow_tf32 = True
        return torch.device("cuda")
    if torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


def describe_device() -> str:
    where = device()
    if where.type == "cuda":
        return f"NVIDIA {torch.cuda.get_device_name(where)}" + (" (bfloat16)" if mixed_precision() else "")
    return {"mps": "the Apple GPU", "cpu": "the processor (slow)"}[where.type]


def mixed_precision() -> bool:
    return device().type == "cuda" and torch.cuda.is_bf16_supported()


def autocast(where: torch.device, mixed: bool = True):
    """bfloat16 on NVIDIA GPUs that support it: about twice as fast, with model weights kept in float32,
    so a model trained there loads anywhere. Apple GPUs and processors stay in float32."""
    if mixed and where.type == "cuda" and torch.cuda.is_bf16_supported():
        return torch.autocast("cuda", dtype=torch.bfloat16)
    return contextlib.nullcontext()


@contextlib.contextmanager
def keep_awake():
    """Stop the computer sleeping during a long run, which would pause it."""
    helper = None
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)  # continuous | system required
    elif sys.platform == "darwin" and shutil.which("caffeinate"):
        helper = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
    try:
        yield
    finally:
        if sys.platform == "win32":
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        if helper:
            helper.terminate()


def encode(tokenizer, texts: list[str]) -> list[list[int]]:
    return tokenizer(texts, truncation=True, max_length=MAX_TOKENS)["input_ids"]


def batches(encoded: list[list[int]], order, size: int, pad: int):
    for start in range(0, len(order), size):
        index = order[start:start + size]
        # Pad to a multiple of 32 so the GPU sees only a few distinct shapes.
        width = min(MAX_TOKENS, math.ceil(max(len(encoded[i]) for i in index) / 32) * 32)
        ids = torch.full((len(index), width), pad)
        mask = torch.zeros((len(index), width), dtype=torch.long)
        for row, i in enumerate(index):
            ids[row, :len(encoded[i])] = torch.tensor(encoded[i])
            mask[row, :len(encoded[i])] = 1
        yield index, ids, mask


@torch.inference_mode()
def predict(model, tokenizer, texts: list[str], size: int = 32, mixed: bool = True) -> np.ndarray:
    """P(late) for each text."""
    model.eval()
    encoded = encode(tokenizer, texts)
    order = sorted(range(len(texts)), key=lambda i: len(encoded[i]))
    output = np.zeros(len(texts))
    where = next(model.parameters()).device
    for index, ids, mask in batches(encoded, order, size, tokenizer.pad_token_id):
        with autocast(where, mixed):
            logits = model(input_ids=ids.to(where), attention_mask=mask.to(where)).logits
        output[index] = logits.float().softmax(-1)[:, 1].cpu().numpy()
    return output


def _fingerprint(rows: list[dict], *settings) -> str:
    digest = hashlib.sha256(repr(settings).encode())
    for row in rows:
        digest.update(row["text"].encode())
    return digest.hexdigest()


def run(*args, **options) -> None:
    """Train and evaluate; see `_run`. The computer is kept awake meanwhile."""
    with keep_awake():
        _run(*args, **options)


def _run(lang: str, epochs: int = 3, batch_size: int = 16, max_steps: int | None = None,
         restart: bool = False, variant: str | None = None, freeze: int = 0, weight_decay: float = 0.01,
         evals_per_epoch: int = 1, train_data: str = "train", fp32: bool = False) -> None:
    """A `variant` is an experiment: saved separately and judged on validation data only.

    freeze: fix the word embeddings and this many lower layers, leaving less room to memorise.
    fp32: stay in float32 on an NVIDIA GPU too (slower; for comparing with Apple GPU runs).
    """
    mixed = not fp32
    config.require_free_space(4)
    torch.manual_seed(SEED)
    name, revision = config.MODEL_NAMES[lang]
    smoke = max_steps is not None
    suffix = "-smoke" if smoke else f"-{variant}" if variant else ""
    folder = config.MODELS / f"{lang}{suffix}"
    folder.mkdir(parents=True, exist_ok=True)
    checkpoint, best_dir = folder / "checkpoint.pt", folder / "best"

    train_rows, val_rows = dataset.read(lang, train_data), dataset.read(lang, "val")
    tokenizer = AutoTokenizer.from_pretrained(name, revision=revision)
    model = AutoModelForSequenceClassification.from_pretrained(
        name, revision=revision, num_labels=2, use_safetensors=True, dtype=torch.float32,
        id2label={0: "early", 1: "late"}, label2id={"early": 0, "late": 1},
    ).to(device())
    frozen = [model.roberta.embeddings, *model.roberta.encoder.layer[:freeze]] if freeze else []
    for module in frozen:
        module.requires_grad_(False)

    def training_mode():
        model.train()
        # Fixed layers run without dropout (which the Apple GPU rejects on layers that are not learning).
        for module in frozen:
            module.eval()
    encoded = encode(tokenizer, [r["text"] for r in train_rows])
    labels = torch.tensor([r["label"] for r in train_rows])
    lengths = [len(e) for e in encoded]
    print(f"{name} on {describe_device() if mixed else device()}: {len(train_rows)} passages, median {int(np.median(lengths))} tokens, "
          f"{np.mean([n >= MAX_TOKENS for n in lengths]):.0%} cut at {MAX_TOKENS}")

    per_epoch = math.ceil(len(train_rows) / batch_size)
    total = per_epoch * epochs
    warmup = max(1, total // 10)
    decay, no_decay = [], []
    for key, parameter in model.named_parameters():
        if parameter.requires_grad:
            (no_decay if parameter.ndim < 2 else decay).append(parameter)
    optimizer = torch.optim.AdamW(
        [{"params": decay, "weight_decay": weight_decay}, {"params": no_decay, "weight_decay": 0.0}], lr=LEARNING_RATE)
    schedule = torch.optim.lr_scheduler.LambdaLR(
        optimizer, lambda s: s / warmup if s < warmup else max(0.0, (total - s) / max(1, total - warmup)))

    step, best, stale = 0, -1.0, 0
    fingerprint = _fingerprint(train_rows, batch_size, epochs, freeze, weight_decay, evals_per_epoch)
    every = math.ceil(per_epoch / evals_per_epoch)
    patience = max(2, evals_per_epoch)
    if checkpoint.exists() and not restart and not smoke:
        state = torch.load(checkpoint, map_location="cpu", weights_only=True)
        if state["fingerprint"] != fingerprint:
            raise SystemExit("The checkpoint belongs to different data or settings. Re-run with --restart.")
        model.load_state_dict(state["model"])
        optimizer.load_state_dict(state["optimizer"])
        schedule.load_state_dict(state["schedule"])
        step, best, stale = state["step"], state["best"], state["stale"]
        print(f"Resuming at step {step}/{total}")

    def save_checkpoint():
        temporary = checkpoint.with_suffix(".tmp")
        torch.save({"model": model.state_dict(), "optimizer": optimizer.state_dict(),
                    "schedule": schedule.state_dict(), "step": step, "best": best, "stale": stale,
                    "fingerprint": fingerprint}, temporary)
        temporary.replace(checkpoint)

    timer, timed_from = None, step

    def validate():
        nonlocal best, stale
        scores = evaluate.evaluate(val_rows, predict(model, tokenizer, [r["text"] for r in val_rows], mixed=mixed))
        score = scores["passages"]["balanced_accuracy"]
        print(f"Step {step} (epoch {step / per_epoch:.2f}): validation balanced accuracy {score:.3f}",
              flush=True)
        if score > best:
            best, stale = score, 0
            model.save_pretrained(best_dir)
            tokenizer.save_pretrained(best_dir)
        else:
            stale += 1
        training_mode()

    while step < total and stale < patience:
        epoch = step // per_epoch
        order = torch.randperm(len(train_rows), generator=torch.Generator().manual_seed(SEED + epoch)).tolist()
        done = step % per_epoch
        training_mode()
        running = []
        for index, ids, mask in batches(encoded, order[done * batch_size:], batch_size, tokenizer.pad_token_id):
            with autocast(device(), mixed):
                output = model(input_ids=ids.to(device()), attention_mask=mask.to(device()),
                               labels=labels[index].to(device()))
            output.loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            schedule.step()
            optimizer.zero_grad(set_to_none=True)
            step += 1
            running.append(output.loss.detach())
            # The first steps compile GPU kernels, so timing starts after them.
            if timer is None and step - timed_from >= 10:
                timer, timed_from = time.monotonic(), step
            if step % 50 == 0 or (smoke and step == max_steps):
                loss = torch.stack(running).mean().item()
                running = []
                pace = ""
                if timer and step > timed_from:
                    seconds = (time.monotonic() - timer) / (step - timed_from)
                    pace = f", {seconds:.2f} s/step, about {(total - step) * seconds / 60:.0f} min left"
                print(f"  epoch {epoch + 1}/{epochs} step {step}/{total} loss {loss:.4f}{pace}", flush=True)
                if not math.isfinite(loss):
                    raise SystemExit("Training diverged (loss is not finite).")
            if smoke and step >= max_steps:
                print("Smoke test finished; nothing was evaluated or kept as a final model.")
                shutil.rmtree(folder)
                return
            position = step % per_epoch
            if position == 0 or (position % every == 0 and per_epoch - position >= every // 2):
                validate()
                save_checkpoint()
                timer, timed_from = None, step
                if stale >= patience:
                    break
            elif step % SAVE_EVERY == 0:
                save_checkpoint()

    if smoke:
        shutil.rmtree(folder)
        return
    model = AutoModelForSequenceClassification.from_pretrained(best_dir).to(device())
    reports = {"model": name, "revision": revision, "train_passages": len(train_rows),
               "device": describe_device() if mixed else str(device())}
    # plus_val and plus_test judge the material added by `discover` and `documents`.
    names = ["val", "plus_val"] + ([] if variant else ["test", "holdout", "plus_test"])
    names = [name for name in names if (config.DATASETS / lang / f"{name}.jsonl").exists()]
    # Training accuracy far above validation accuracy is the sign of memorising.
    sample = random.Random(SEED).sample(train_rows, min(1500, len(train_rows)))
    reports["train_sample"] = evaluate.evaluate(
        sample, predict(model, tokenizer, [r["text"] for r in sample], mixed=mixed))
    print("Training sample balanced accuracy "
          f"{reports['train_sample']['passages']['balanced_accuracy']:.3f}")
    for split in names:
        rows = dataset.read(lang, split)
        reports[split] = evaluate.evaluate(rows, predict(model, tokenizer, [r["text"] for r in rows], mixed=mixed))
        evaluate.show(f"{name}, {split}", reports[split])
    (folder / "metrics.json").write_text(json.dumps(reports, indent=2, ensure_ascii=False), encoding="utf-8")
    checkpoint.unlink(missing_ok=True)
    print(f"Best model saved in {best_dir}")
