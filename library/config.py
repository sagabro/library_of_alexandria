"""Settings. Edit the crawl list here."""
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = DATA / "raw"
DATASETS = DATA / "datasets"
BACKUPS = DATA / "backups"
MODELS = ROOT / "models"
OVERRIDES = ROOT / "data_overrides" / "dates.csv"
CORPUS_DB = DATA / "corpus.db"
CRAWL_DB = DATA / "crawl.db"

# Years are integers; BC years are negative.
CUTOFF_YEAR = 270
# Latin works starting after this are left out of training (avoids trivially modern Latin).
LATE_LATIN_LIMIT = 900
# Greek works starting after this are left out of training (post-Byzantine and modern Greek).
LATE_GREEK_LIMIT = 1453

USER_AGENT = "classics-library-bot/0.1"
# Wikimedia asks automated clients to say how to reach their operator (a web page or email address).
# Nothing is sent unless you set this variable, and it is sent to Wikimedia sites only.
CONTACT_VARIABLE = "LIBRARY_CONTACT"


def contact() -> str:
    return os.environ.get(CONTACT_VARIABLE, "").strip()


def wikimedia_user_agent() -> str:
    return f"{USER_AGENT} ({contact()})" if contact() else USER_AGENT

GREEK_REPOS = [
    # (repository, branch, label). Order matters: the first repository wins on duplicates.
    ("PerseusDL/canonical-greekLit", "master", "Perseus canonical-greekLit"),
    ("OpenGreekAndLatin/First1KGreek", "master", "First1KGreek"),
]
# Patristic Text Archive: dates each work individually. Its authors are mapped to TLG numbers where the
# same person (or a namesake it would be unsafe to separate) is already in the other collections,
# so that one author can never sit in both the training and the test data.
PATRISTIC_REPO = ("PatristicTextArchive/pta_data", "public", "Patristic Text Archive")
PATRISTIC_SKIP = {"pta9999", "pta0099"}  # Bible and catenae: no usable dates
PATRISTIC_AUTHORS = {
    "pta0002": "tlg2062", "pta0003": "tlg2018", "pta0004": "tlg4089", "pta0005": "tlg4090", "pta0007": "tlg2042",
    "pta0012": "tlg2048", "pta0022": "tlg2035", "pta0023": "tlg2041", "pta0029": "tlg2035",
    "pta0037": "tlg2115", "pta0038": "tlg1419",
}
GLAUX_BASE = "https://raw.githubusercontent.com/alekkeersmaekers/glaux/main"
# Latin editions used by `discover`. Their texts join the library but never the training data.
LATIN_REPOS = [
    # (repository, branch, label). Order matters: the first repository wins on duplicates.
    ("PerseusDL/canonical-latinLit", "master", "Perseus canonical-latinLit"),
    ("OpenGreekAndLatin/csel-dev", "master", "CSEL (Open Greek and Latin)"),
]
# The names those editions use, and the names LatinISE (which gives the dates) uses for the same people.
LATIN_NAMES = {
    "Apuleius": "Apuleius, Lucius", "Arnobius of Sicca": "Arnobius", "Augustine": "Augustinus Hipponensis",
    "Augustine, Saint": "Augustinus Hipponensis", "Bede the Venerable": "Beda Venerabilis",
    "Boethius": "Boethius, Anicius Manlius Severinus", "Catullus, C. Valerius": "Catullus",
    "Claudian": "Claudianus, Claudius", "Columella, Lucius Junius Moderatus": "Columella, Lucius Iunius Moderatus",
    "Ennodius, Magnus Felix": "Ennodius", "Eucherius of Lyon, Saint": "Eucherius Arelas: Sanctus",
    "Florus, Lucius Annaeus": "Florus", "Hilary, Saint, Archbishop of Arles": "Hilarius Arelatensis",
    "Hilary, Saint, Bishop of Poitiers": "Hilarius Pictauiensis", "Horace": "Horatius",
    "Jerome, Saint": "Hieronymus Stridonensis", "Julius Caesar": "Caesar, Caius Iulius",
    "Juvenal": "Iunius Iuuenalis", "Juvencus, Caius Vettius Aquilinus": "Vettius Aquilinus Iuuencus",
    "Lactantius": "Lactantius, Lucius Caecilius Firmianus", "Lucan": "Lucanus", "Martial": "Martialis",
    "Ovid": "Ovidius Naso, Publius", "P. Vergilius Maro (Virgil)": "Vergilius",
    "Paulinus of Nola, Saint": "Paulinus Nolanus", "Paulinus of Pella": "Paulinus Pellaeus",
    "Petronius Arbiter": "Petronius", "Pliny, the Younger": "Plinius Gaius, Cecilius Secundus",
    "Proba": "Faltonia Betitia Proba", "Propertius, Sextus": "Propertius",
    "Prudentius": "Prudentius, Aurelius Clemens", "Quintilian": "Quintilianus, Marcus Fabius",
    "Rufinus, of Aquileia": "Rufinus", "Ruricius I, Bishop of Limoges": "Ruricius Lemovicensis Episcopus",
    "Sallust": "Sallustius Crispus, Caius", "Sanctus Ambrosius": "Ambrosius Mediolanensis",
    "Silius Italicus, Tiberius Catius": "Silius Italicus",
    "Tacitus, Cornelius": "Tacitus, Publius (Gaius) Cornelius", "Terence": "Terentius",
    "Tertullian": "Tertullianus, Quintus Septimius Florens", "Titus Livius (Livy)": "Livius, Titus",
    "Valerius Flaccus, Gaius": "Valerius Flaccus", "Victor, Claudius Marius": "Marius Victor",
    "Orientius, Saint": "Orientius",
}
# Open editions and OCR of public-domain books beyond Perseus and First1KGreek, pinned to one release.
OPEN_GREEK = ("open-greek/open-greek-corpus", "corpus-2026-11-28")
OPEN_GREEK_SKIP = {"byzantine_vernacular"}  # medieval vernacular Greek, not the ancient language

# Dated texts that are not books (papyri, inscriptions): extra training data with their own database.
DOCUMENTS_DB = DATA / "documents.db"
IDP_REPOSITORY = "https://github.com/papyri/idp.data.git"
IDP_FOLDERS = ("DDbDP", "HGV_meta_EpiDoc")  # documentary texts, and the dates and places that go with them
# PHI inscriptions as normalised by E. Cullhed: (dataset, pinned revision, file). No licence is asserted for
# them, because the Packard Humanities Institute sets its own terms, so they are only fetched on request.
INSCRIPTIONS = ("Ericu950/Inscriptions_2", "31d319f18b4a84e95ba639000cbe090cba3c6674",
                "synthetic_editions_with_ithaca_text_fix.jsonl")
LATINISE_URL = (
    "https://lindat.mff.cuni.cz/repository/server/api/core/bitstreams/"
    "9d2404a0-04b1-48f5-a189-a2745b5c1cad/content"
)
LATINISE_SHA256 = "74553e781f8b0fc43b5a35d76d315932f5323ae9cfd9903f3cc69c8fcd494388"

MODEL_NAMES = {
    # (Hugging Face model, pinned revision)
    "greek": ("bowphs/GreBerta", "3dce05464f1f429d68acd9b09e117632490c92d4"),
    "latin": ("bowphs/LaBerta", "94fab85783dca8a16529cda2b58760d03bd5d9c1"),
}

# The crawler only visits these hosts, under these path prefixes.
# remacle.org is deliberately absent: its robots.txt declares ai-train=no.
CRAWL_SITES = {
    "el.wikisource.org": {
        "wikimedia": True,
        "prefixes": ["/wiki/"],
        "license": "CC BY-SA 4.0 (Wikisource)",
        "seeds": [
            "https://el.wikisource.org/wiki/Κατηγορία:Αρχαία_και_Κλασική_γραμματεία",
            "https://el.wikisource.org/wiki/Συγγραφέας:Όμηρος",
        ],
    },
    "la.wikisource.org": {
        "wikimedia": True,
        "prefixes": ["/wiki/"],
        "license": "CC BY-SA 4.0 (Wikisource)",
        "seeds": [
            "https://la.wikisource.org/wiki/Categoria:Latinitas_Classica",
            "https://la.wikisource.org/wiki/Categoria:Latinitas_Antiqua",
        ],
    },
    "www.thelatinlibrary.com": {
        "prefixes": ["/"],
        "license": "unknown (site offers texts for personal or educational use)",
        "seeds": ["https://www.thelatinlibrary.com/classics.html"],
    },
}


def require_free_space(gigabytes: float) -> None:
    free = shutil.disk_usage(ROOT).free / 1e9
    if free < gigabytes:
        raise SystemExit(
            f"Only {free:.1f} GB free; this step wants at least {gigabytes} GB. Free some space and re-run."
        )
