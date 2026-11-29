import unicodedata

from library import normalize, sources

TEI = """<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0">
 <teiHeader><fileDesc><titleStmt><title>Ἰλιάς</title><author>Homer</author></titleStmt>
 <publicationStmt><availability><licence target="https://example.org/by-sa">BY-SA</licence></availability>
 </publicationStmt></fileDesc></teiHeader>
 <text><body><div type="edition">
  <div type="textpart" subtype="book" n="1"><head>Editor heading</head>
   <l>μῆνιν ἄειδε<note>an editorial note</note> θεὰ</l>
   <l>Πηλη<lb break="no"/>ϊάδεω <app><lem>Ἀχιλῆος</lem><rdg>variant</rdg></app></l>
  </div>
  <div type="textpart" subtype="book" n="2"><p><choice><sic>wrong</sic><corr>ἄλλοι</corr></choice> μέν</p></div>
 </div></body></text>
</TEI>""".encode()


def test_tei_keeps_the_text_and_drops_the_apparatus():
    parsed = sources.parse_tei(TEI)
    assert parsed["author"] == "Homer" and parsed["license"] == "https://example.org/by-sa"
    assert [title for title, _ in parsed["sections"]] == ["book 1", "book 2"]
    assert parsed["sections"][0][1] == "μῆνιν ἄειδε θεὰ\nΠηληϊάδεω Ἀχιλῆος"
    assert parsed["sections"][1][1] == "ἄλλοι μέν"


def test_entities_are_not_expanded(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("do-not-read")
    xml = (f'<!DOCTYPE TEI [<!ENTITY x SYSTEM "file://{secret}">]>'
           "<TEI><text><body><p>text &x; more</p></body></text></TEI>").encode()
    assert "do-not-read" not in str(sources.parse_tei(xml))


def test_greek_cleaning_is_the_same_for_nfd_and_edited_text():
    plain = "μῆνιν ἄειδε θεὰ Πηληϊάδεω Ἀχιλῆος"
    edited = unicodedata.normalize("NFD", "Μῆνιν, [ἄ]ειδε 12 θεὰ· ⟨Πηληϊάδεω⟩ Ἀχιλῆος. (note)")
    assert normalize.normalize_for_model(edited, "greek") == normalize.normalize_for_model(plain, "greek")


def test_greek_final_sigma_lunate_sigma_and_elision():
    assert normalize.words("ΛΌΓΟΣ ϲοφόϲ δ' ἀλλ᾽", "greek") == ["λόγος", "σοφός", "δ’", "ἀλλ’"]


def test_latin_spelling_conventions_are_unified():
    assert normalize.words("Iam Vergilius; jam uergilius. Cælum 12", "latin") == [
        "iam", "uergilius", "iam", "uergilius", "caelum"]


def test_language_detection():
    greek = "μῆνιν ἄειδε θεὰ Πηληϊάδεω Ἀχιλῆος οὐλομένην ἣ μυρί’ Ἀχαιοῖς ἄλγε’ ἔθηκε " * 20
    modern = "Αυτό είναι ένα κείμενο στα νέα ελληνικά που δεν πρέπει να μπει στη βιβλιοθήκη " * 20
    latin = "Gallia est omnis diuisa in partes tres, quarum unam incolunt Belgae, aliam Aquitani " \
            "et tertiam qui ipsorum lingua Celtae, nostra Galli appellantur, sed non est ita " * 10
    english = "This is the story of the library and what was in it for the people that are here " * 20
    assert normalize.detect_language(greek) == "greek"
    assert normalize.detect_language(modern) is None
    assert normalize.detect_language(latin) == "latin"
    assert normalize.detect_language(english) is None
    assert normalize.detect_language("μῆνιν ἄειδε θεὰ") is None  # too short


def test_latinise_parsing():
    lines = [
        '<doc id="LC" n="1" author="Tester" date="46 B.C." century="cent. 1 B. C." title="T" genre="prose">',
        '<book title="1">', "<p>", '<s n="1">', "Gallia\tN\tGallia", "<g/>", ",\tPUN\t,", "est\tV\tsum",
        "</s>", "</p>", "</book>", '<book title="2">', "arma\tN\tarma", "</book>", "</doc>",
    ]
    [(meta, sections)] = list(sources.parse_latinise(lines))
    assert meta["author"] == "Tester"
    assert sections == [["book 1", "Gallia, est"], ["book 2", "arma"]]


def test_edition_choice_prefers_first_repository_then_newest():
    trees = [
        ("a/perseus", "master", "P", ["data/tlg0012/tlg001/tlg0012.tlg001.perseus-grc1.xml",
                                      "data/tlg0012/tlg001/tlg0012.tlg001.perseus-grc2.xml",
                                      "data/tlg0012/tlg001/tlg0012.tlg001.perseus-eng1.xml"]),
        ("b/first", "master", "F", ["data/tlg0012/tlg001/tlg0012.tlg001.1st1K-grc9.xml",
                                    "data/tlg0099/tlg001/tlg0099.tlg001.1st1K-grc1.xml"]),
    ]
    chosen = sources.pick_editions(trees)
    assert [c["url"].rsplit("/", 1)[1] for c in chosen] == [
        "tlg0012.tlg001.perseus-grc2.xml", "tlg0099.tlg001.1st1K-grc1.xml"]
