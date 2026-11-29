# My Digital Library of Alexandria, AD 270

Collects Greek and Latin literature written by AD 270, crawls a few classical-text sites for more, and
uses two small fine-tuned models to estimate the date of anything scholarship has not dated.

"Would have been in the library" means *composed in Greek or Latin by 270*. No catalogue of the real
holdings is used, so treat every entry as a plausible holding.

## Setup

```bash
source .venv/bin/activate
pip install -r requirements.txt
```

## Use

Run these from the project folder.

| Command | What it does |
|---|---|
| `python -m library fetch --holdout` | Download the collections and load them into `my_library.db` |
| `python -m library crawl --max-pages 300` | Crawl the allow-listed sites (resumes where it stopped) |
| `python -m library discover` | Search every source for more books, then estimate dates for the new ones |
| `python -m library documents` | Collect dated papyri as extra training data (`--inscriptions` adds PHI) |
| `python -m library dataset` | Build the training data |
| `python -m library train --lang greek` | Baseline, then fine-tune and evaluate (repeat with `latin`) |
| `python -m library score` | Estimate dates for undated, borderline and crawled works |
| `python -m library report` | Count what has been collected |
| `python -m library gui` | Open the web interface in your browser |
| `python -m library check` | Say whether this computer is ready to train (GPU, PyTorch, data) |
| `python -m library bundle datasets` / `bundle models` | Zip the training data or the trained models to move them |
| `python -m library unbundle FILE.zip` | Unpack such a zip here (anything it replaces is kept in `bundles/`) |
| `uvicorn data_base:app --reload` | Browse the library API |

Training resumes from its last checkpoint if interrupted, and keeps the computer from sleeping while it
runs. Plug the laptop in. It uses an NVIDIA GPU if there is one (in bfloat16, about twice as fast), else
the Apple GPU, else the processor. A model trained on one works on the others.

## Training on an NVIDIA GPU

Collect texts and build datasets on the Mac; train wherever the GPU is. Only code is on GitHub, so the
data travels as a zip.

1. The datasets zip is a release in the private repository `sagabro/library_of_alexandria-data`. Setup
   downloads it if the GitHub CLI is installed and logged in (`winget install GitHub.cli`, then
   `gh auth login`); otherwise copy it into `bundles/` yourself. After rebuilding datasets on the Mac,
   publish a new one: `python -m library bundle datasets`, then
   `gh release create datasets-<date> bundles/datasets-<date>.zip --repo sagabro/library_of_alexandria-data`.
2. On a Windows laptop (Python 3.12–3.14 from python.org, current NVIDIA driver), in PowerShell:

   ```powershell
   git clone https://github.com/sagabro/library_of_alexandria.git
   cd library_of_alexandria
   powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1
   powershell -ExecutionPolicy Bypass -File scripts\train_windows.ps1
   ```

   On Linux: `bash scripts/setup.sh` then `bash scripts/train.sh`. Setup installs PyTorch built for
   CUDA 13.0, which RTX 50-series cards need, unpacks the data and runs `check`. If `check` says the
   driver is too old, update it, or set up with `-Cuda cu128` (`CUDA=cu128` on Linux). The first run
   downloads GreBerta and LaBerta (about 1 GB). Training trains `train_plus` variants for both languages
   (`-Main` also retrains the main models), then writes `bundles/models-*.zip`.
3. Back on the Mac: `python -m library unbundle bundles/models-<date>.zip`. Compare
   `models/greek-plus/metrics.json` with `models/greek/metrics.json`, then score with the new model:
   `python -m library score --variant plus`.

`--fp32` turns bfloat16 off, for runs that must match the Mac's float32 exactly.

## Finding more books

`python -m library discover` runs these in turn. Run `fetch` once first. It can be stopped with Ctrl+C
and run again; it carries on and does not download the same thing twice.

| Step | What it adds |
|---|---|
| GLAUx | Every dated Greek text it lists that your collections lack |
| Open Greek Corpus | Greek works from open editions and OCR of public-domain books, dated through their TLG numbers |
| Latin editions | Perseus canonical-latinLit and CSEL, minus what LatinISE already has |
| Web crawl | The sites in `CRAWL_SITES` (`--max-pages`, `--max-depth`; `--max-pages 0` skips it) |
| Models | An estimate for each new work with no scholarly date (`--no-score` skips it) |

Copies of texts already held are skipped, recognised by shared word sequences, so very short fragments
can slip through. The new collection texts are marked `extra`. Works dated after 270 are kept for training
and never join the library. The Open Greek Corpus is pinned to one release (`OPEN_GREEK` in
`library/config.py`); its medieval vernacular texts are left out, and its uncorrected OCR is in the
library to read but not used for training. Latin editions are dated by matching the author's name to
LatinISE (`LATIN_NAMES` lists the spellings); authors with no match are left to the model. A model
estimate says what a text reads like, so check anything that matters to you.

## More training data

The standard files (`train`, `val`, `test`, `holdout` in `data/datasets/<language>/`) never change once
made, so results stay comparable. `dataset` also writes three files that add the `extra` works and the
documents below:

| File | What it holds |
|---|---|
| `train_plus` | The training authors' works plus every new author's and document group's material assigned to training |
| `plus_val` | New material whose authors or groups are held out for validation |
| `plus_test` | The same, held out for one final check |

Labels are `0` for written by AD 270 and `1` for after it, as everywhere in this project. Works whose
date range straddles 270 are left out, and Greek works begun after 1453 (`LATE_GREEK_LIMIT`) are too.
An author or group is in exactly one split: extra works keep their author's split, new authors and
groups are split 80/10/10 and pinned in `splits.json`, and authors of the holdout texts are never trained
on. Early and late passages are balanced within each material (literature, OCR'd literature, papyri,
inscriptions), so the kind of text can never stand in for its date. Documents make up at most half as
many passages as literature. Scores are reported per material.

Documents are dated texts that are not books. They live in `data/documents.db` and never join the library.

| Command | What it collects |
|---|---|
| `python -m library documents` | Greek documentary papyri from papyri.info (DDbDP texts, HGV dates), grouped by publication volume |
| `python -m library documents --inscriptions` | Also PHI Greek inscriptions, grouped by region |

Only text the papyrus or stone preserves is kept: modern restorations are dropped, because editors
restore the formulae they expect for the date they assign, and a text more than half restored is left
out. Spelling is the editors' regularised form, as in literary editions. Texts under 40 words are left
out. Literary papyri are not used: a copy's date only says the work existed by then, and most are
copies of books you already hold.

The inscriptions come from `Ericu950/Inscriptions_2`, which asserts no licence: PHI sets its own terms
of use, which could not be checked. They are fetched only when you ask, and only the transcribed edition
is read, never the dataset's machine-generated `synthetic` fields. Papyri and inscriptions are written in
other registers than books and many contain their own date (a regnal year, say), so compare a model
trained on `train_plus` with the standard one before switching:

```bash
python -m library train --lang greek --baseline-only --train-data train_plus     # minutes, no GPU
python -m library train --lang greek --variant plus --train-data train_plus
```

## Web interface

`python -m library gui` serves it at http://127.0.0.1:8000/ui/ until you press Ctrl+C
(`--port` and `--no-browser` are optional). It answers only to this computer.

| Page | What you can do |
|---|---|
| Library | Search titles and authors (case and accents ignored), filter and sort |
| A book | See its date, source and model estimate; read it, search a chapter, use ← and → |
| Overview | Charts of the collection; click a bar to list those works |
| Date a passage | Paste Greek or Latin and get the model's estimate |
| Find books | Start `discover` (crawl included), watch its log, stop it, then view the newest books |

**Add book** creates your own entries. Only those can be deleted or given new chapters here; collected
books are left to `fetch`, `crawl` and `discover`. Estimates run on a book or passage are shown, not saved:
`score` and `discover` write them to the database. Training stays on the command line. To include
Wikisource in a search started here, set `LIBRARY_CONTACT` before starting the interface.

### Including Wikisource

Wikimedia asks automated clients to say how to reach their operator, so the crawler skips Wikisource
unless you choose to share contact details. They are sent to Wikimedia sites only.

```bash
LIBRARY_CONTACT="a web page or email you are happy to share" python -m library crawl --max-pages 300
```

Edit `CRAWL_SITES` in `library/config.py` to add sites. Check each site's terms and `robots.txt` first.

## Experiments

| Command | What it tests |
|---|---|
| `python -m ml.experiments --lang greek` | Number of late authors, memorising authors, signs of imitation |
| `python -m ml.bakeoff --lang greek` | Seventeen classical classifiers, cross-validated by author |
| `python -m ml.scratch --lang greek` | Three small neural networks trained from nothing |
| `python -m library train --lang greek --variant frozen --freeze 8 --weight-decay 0.1 --evals-per-epoch 4 --epochs 2` | A transformer variant, judged on validation data only |

Results are saved under `models/greek/`. `score` still uses `models/<language>/best`. On a Mac, XGBoost
needs OpenMP (`brew install libomp`). Choose between models on validation results and keep the test file
for one final check.

## What goes into the database

`books`, `authors` and `chapters` keep their original shape. A new `provenance` table records, per book:
source address, licence, language, date range, where the date came from, and the model's estimate.

| `status` | Meaning |
|---|---|
| `held` | Latest scholarly date is 270 or earlier |
| `possible` | Date range straddles 270 |
| `unknown` | No date; includes everything the crawler finds |

Works dated wholly after 270 are used for training and are not loaded. `books.date` is the latest
plausible year (negative for BC). `model_score` is the model's probability of "written after 270".
A model estimate never replaces a scholarly date.

```sql
SELECT a.name, b.title, p.model_score, p.model_label
FROM provenance p JOIN books b ON b.id = p.book_id JOIN authors a ON a.id = b.author_id
WHERE p.model_score IS NOT NULL ORDER BY p.model_score;
```

## Dates

Greek dates come from, in order: `data_overrides/dates.csv`, GLAUx (per work), then Wikidata author
life dates (per author, widened to a cautious writing period). To correct one, add a line to the CSV and
run `fetch` again:

```csv
tlg_author,tlg_work,start,end,note
0041,001,1,100,pseudepigraphic letters
```

Latin dates come from LatinISE.

## Limits of the models

- They judge language and style. They cannot say whether the library owned a book.
- Wikidata dates the *named* author, so forged or misattributed works can carry the wrong date.
- Authors never cross train and test, but there are few late Greek authors, so Greek test scores are noisy.
- GreBerta and LaBerta were pretrained on broad classical corpora, so scores may be optimistic.
- Genre can act as a shortcut (for example, much late writing is Christian). Check the per-genre scores
  in `models/<language>/metrics.json`.
- Later writers who imitate classical style, and quotations inside later books, will mislead them.
- Spelling is unified before the model sees it (case and punctuation removed; Latin v→u and j→i).

## Sources and licences

| Source | Licence |
|---|---|
| [Perseus canonical-greekLit](https://github.com/PerseusDL/canonical-greekLit) | CC BY-SA 4.0 |
| [First1KGreek](https://github.com/OpenGreekAndLatin/First1KGreek) | CC BY-SA 4.0 |
| [GLAUx](https://github.com/alekkeersmaekers/glaux) | Per text; see its `metadata.txt` |
| [Open Greek Corpus](https://github.com/open-greek/open-greek-corpus) | CC BY-SA 4.0; its own OCR also CC BY 4.0; some texts public domain (per work) |
| [papyri.info](https://github.com/papyri/idp.data) (DDbDP texts, HGV metadata) | CC BY 3.0 |
| [PHI Greek Inscriptions](https://inscriptions.packhum.org) via [Ericu950/Inscriptions_2](https://huggingface.co/datasets/Ericu950/Inscriptions_2) | None asserted; PHI's own terms apply |
| [Perseus canonical-latinLit](https://github.com/PerseusDL/canonical-latinLit) | CC BY-SA 4.0 |
| [CSEL, Open Greek and Latin](https://github.com/OpenGreekAndLatin/csel-dev) | CC BY-SA 4.0 (stated in each file) |
| [LatinISE v6](https://lindat.mff.cuni.cz/repository/server/api/core/items/d4d895a3-19e9-41af-97ea-8b758d6ae6a4) | CC BY-SA 4.0 |
| [Wikidata](https://www.wikidata.org) | CC0 |
| [GreBerta](https://huggingface.co/bowphs/GreBerta), [LaBerta](https://huggingface.co/bowphs/LaBerta) (Riemenschneider & Frank, 2023) | Apache-2.0 |

Crawled pages keep their site's terms. The Latin Library offers its texts for personal or educational
use, so do not redistribute your database without checking each row's licence.

## Tests

```bash
python -m pytest tests
```
