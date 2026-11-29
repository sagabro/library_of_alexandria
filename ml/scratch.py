"""Neural networks trained from nothing on the letters of each passage.

    python -m ml.scratch --lang greek

No pretrained knowledge: unlike GreBerta and LaBerta, these have seen only the training authors.
They are stopped early on the validation file, like the transformers. Test authors are never read.
"""
import argparse
import copy
import json
import os
import time
import unicodedata

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from library import config

from . import dataset, evaluate
from .train import device

LENGTH = 1280  # letters and accent marks per passage
SEED = dataset.SEED


def alphabet(rows) -> dict[str, int]:
    seen = sorted({c for r in rows for c in unicodedata.normalize("NFD", r["text"])})
    return {c: i for i, c in enumerate(seen, 2)}  # 0 pads, 1 is unknown


def encode(rows, letters) -> torch.Tensor:
    table = torch.zeros((len(rows), LENGTH), dtype=torch.long)
    for i, row in enumerate(rows):
        text = unicodedata.normalize("NFD", row["text"])[:LENGTH]
        table[i, :len(text)] = torch.tensor([letters.get(c, 1) for c in text])
    return table


class BagOfLetterGroups(nn.Module):
    """fastText-like: average learned vectors of short letter sequences."""

    def __init__(self, size: int):
        super().__init__()
        self.embed = nn.Embedding(size, 48, padding_idx=0)
        self.groups = nn.Conv1d(48, 128, 4)
        self.out = nn.Sequential(nn.Dropout(0.5), nn.Linear(128, 2))

    def forward(self, ids):
        x = F.gelu(self.groups(self.embed(ids).transpose(1, 2)))
        return self.out(x.mean(-1))


class LetterCNN(nn.Module):
    def __init__(self, size: int):
        super().__init__()
        self.embed = nn.Embedding(size, 64, padding_idx=0)
        self.convs = nn.ModuleList(nn.Conv1d(64, 128, k, padding=k // 2) for k in (3, 5, 7))
        self.deeper = nn.Conv1d(384, 192, 5, padding=2)
        self.out = nn.Sequential(nn.Dropout(0.5), nn.Linear(384, 128), nn.GELU(), nn.Dropout(0.3),
                                 nn.Linear(128, 2))

    def forward(self, ids):
        x = self.embed(ids).transpose(1, 2)
        x = torch.cat([F.gelu(c(x))[..., :ids.shape[1]] for c in self.convs], dim=1)
        x = F.gelu(self.deeper(F.max_pool1d(x, 2)))
        return self.out(torch.cat([x.amax(-1), x.mean(-1)], dim=1))


class Block(nn.Module):
    def __init__(self, width: int, heads: int):
        super().__init__()
        self.heads = heads
        self.norm1, self.norm2 = nn.LayerNorm(width), nn.LayerNorm(width)
        self.qkv, self.merge = nn.Linear(width, 3 * width), nn.Linear(width, width)
        self.ff = nn.Sequential(nn.Linear(width, 4 * width), nn.GELU(), nn.Dropout(0.2),
                                nn.Linear(4 * width, width))

    def forward(self, x):
        batch, length, width = x.shape
        q, k, v = self.qkv(self.norm1(x)).view(batch, length, 3, self.heads, -1).permute(2, 0, 3, 1, 4)
        # No attention dropout: the Apple GPU does not support it here.
        a = F.scaled_dot_product_attention(q, k, v).transpose(1, 2).reshape(batch, length, width)
        x = x + self.merge(a)
        return x + self.ff(self.norm2(x))


class SmallTransformer(nn.Module):
    def __init__(self, size: int, width: int = 192):
        super().__init__()
        self.embed = nn.Embedding(size, 64, padding_idx=0)
        self.shrink = nn.Conv1d(64, width, 8, stride=4, padding=2)  # groups of letters become tokens
        self.position = nn.Parameter(torch.randn(1, LENGTH // 4, width) * 0.02)
        self.blocks = nn.ModuleList(Block(width, 6) for _ in range(4))
        self.out = nn.Sequential(nn.LayerNorm(width), nn.Dropout(0.3), nn.Linear(width, 2))

    def forward(self, ids):
        x = self.shrink(self.embed(ids).transpose(1, 2)).transpose(1, 2)
        x = x + self.position[:, :x.shape[1]]
        for block in self.blocks:
            x = block(x)
        return self.out(x.mean(1))


# name -> (model, learning rate, most epochs)
MODELS = {
    "from scratch: bag of letter groups": (BagOfLetterGroups, 2e-3, 8),
    "from scratch: letter CNN": (LetterCNN, 1e-3, 8),
    "from scratch: small transformer": (SmallTransformer, 4e-4, 10),
}


@torch.inference_mode()
def predict(model, table) -> np.ndarray:
    model.eval()
    where = device()
    parts = [model(table[i:i + 128].to(where)).softmax(-1)[:, 1].cpu() for i in range(0, len(table), 128)]
    return torch.cat(parts).numpy()


def fit(name, build, rate, epochs, train, val, letters) -> tuple[dict, np.ndarray]:
    torch.manual_seed(SEED)
    where = device()
    model = build(len(letters) + 2).to(where)
    inputs, held = encode(train, letters), encode(val, letters)
    labels = torch.tensor([r["label"] for r in train])
    optimizer = torch.optim.AdamW(model.parameters(), lr=rate, weight_decay=0.05)
    steps = epochs * (len(train) // 64)
    schedule = torch.optim.lr_scheduler.OneCycleLR(optimizer, rate, total_steps=steps, pct_start=0.15)
    best, best_state, best_epoch, stale = -1.0, None, 0, 0
    started = time.monotonic()
    for epoch in range(1, epochs + 1):
        model.train()
        order = torch.randperm(len(train), generator=torch.Generator().manual_seed(SEED + epoch))
        for step in range(len(train) // 64):
            index = order[step * 64:(step + 1) * 64]
            loss = F.cross_entropy(model(inputs[index].to(where)), labels[index].to(where), label_smoothing=0.05)
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            schedule.step()
        probabilities = predict(model, held)
        score = evaluate.evaluate(val, probabilities)["passages"]["balanced_accuracy"]
        print(f"  {name} epoch {epoch}: validation {score:.3f} ({time.monotonic() - started:.0f}s)", flush=True)
        if score > best:
            best, best_state, best_epoch, stale = score, copy.deepcopy(model.state_dict()), epoch, 0
        else:
            stale += 1
        if stale >= 3:
            break
    model.load_state_dict(best_state)
    probabilities = predict(model, held)
    report = evaluate.evaluate(val, probabilities)
    sample = train[::max(1, len(train) // 1500)]
    seen = evaluate.evaluate(sample, predict(model, encode(sample, letters)))
    folder = config.MODELS / f"{val[0]['lang']}-scratch"
    folder.mkdir(parents=True, exist_ok=True)
    torch.save({"state": best_state, "letters": letters}, folder / f"{build.__name__}.pt")
    return {"validation": round(report["passages"]["balanced_accuracy"], 3),
            "validation works": round(report["works"]["balanced_accuracy"], 3),
            "training sample": round(seen["passages"]["balanced_accuracy"], 3),
            "best epoch": best_epoch, "parameters": sum(p.numel() for p in model.parameters()),
            "200-270": report["boundary"].get("200-270"),
            "271-400": report["boundary"].get("271-400")}, probabilities


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--lang", choices=["greek", "latin"], required=True)
    lang = parser.parse_args().lang
    os.chdir(config.ROOT)
    train, val = dataset.read(lang, "train"), dataset.read(lang, "val")
    for row in val:
        row["lang"] = lang
    letters = alphabet(train)
    report, saved = {}, {}
    out = config.MODELS / lang
    out.mkdir(parents=True, exist_ok=True)
    for name, (build, rate, epochs) in MODELS.items():
        report[name], saved[name] = fit(name, build, rate, epochs, train, val, letters)
        print(f"{name}: {json.dumps(report[name])}", flush=True)
        (out / "scratch.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    np.savez_compressed(out / "scratch_validation.npz", **saved)


if __name__ == "__main__":
    main()
