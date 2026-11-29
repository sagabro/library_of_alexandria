from library import corpus
from ml import giveaways


def work(author, status, text):
    return corpus.Work(f"t:{author}:{status}", "latin", author, author, "t", "", 1, 2, "t", status, "t", "t",
                       "collection", [["s", text]])


def test_late_words_come_from_other_late_authors_and_never_from_early_ones():
    works = [work("e", "held", "arma uirum"), *(work(f"l{i}", "excluded", "arma comitatus") for i in range(4)),
             work("unlisted", "excluded", "nouum")]
    lexicon = giveaways.Lexicon(works, "latin", {"e"}, {f"l{i}" for i in range(4)})
    assert set(lexicon.late) == {"comitatus"}
    assert lexicon.rate(["comitatus", "arma"]) == 0.5
    three = giveaways.Lexicon(works[:4], "latin", {"e"}, {"l0", "l1", "l2"})
    assert three.rate(["comitatus"]) == 1.0
    assert three.rate(["comitatus"], author="l0") == 0.0  # only two *other* authors use it


def test_syllables_and_rhythm():
    # λό-γος και ἄν-θρω-πος, with a diphthong counted once
    assert giveaways.syllable_accents("λόγος καὶ ἄνθρωπος") == [True, False, True, True, False, False]
    assert giveaways.syllable_accents("Μαΐου") == [False, True, False]  # diaeresis splits the vowels
    two_between = "λόγος ἀνθρώπου."  # accents on λό and θρώ with two unaccented syllables between
    assert giveaways.rhythm(two_between * 40) == 1.0
    assert giveaways.rhythm(two_between) is None  # too few sentence endings to judge
