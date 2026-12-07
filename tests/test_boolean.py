from pathlib import Path

import pytest

from app.boolean.engine import And, Document, Field, Near, Not, Or, parse

SEED = Path(__file__).resolve().parent.parent / "app" / "seed_data"
BMW = (SEED / "bmw_company.bool").read_text(encoding="utf-8")
ZURICH = (SEED / "zurich_company.bool").read_text(encoding="utf-8")


def m(query, text, my=False, lang=None):
    r = parse(query)
    assert r.ok, r.error
    return r.matches(Document(text, my, lang))


def warn_texts(query):
    return [w.message for w in parse(query).warnings]


# ---------------------------------------------------------------- operators


def test_and_or_not_parentheses():
    q = '(BMW OR MINI) AND Malaysia NOT Singapore'
    assert m(q, "BMW opens in Malaysia")
    assert m(q, "MINI in Malaysia")
    assert not m(q, "BMW opens in Malaysia and Singapore")
    assert not m(q, "BMW opens in Thailand")


def test_operators_case_insensitive():
    assert m("bmw or audi", "Audi news")
    assert m("bmw and malaysia", "BMW Malaysia")
    assert m("bmw not audi", "BMW only")
    assert not m("bmw not audi", "BMW vs Audi")
    assert m("bmw near/3 malaysia", "BMW comes to Malaysia")
    assert any("Lower-case operator" in w for w in warn_texts("bmw or audi"))


def test_implicit_and_with_warning():
    assert m('"BMW" "Malaysia"', "BMW in Malaysia")
    assert not m('"BMW" "Malaysia"', "BMW in Germany")
    assert any("read as AND" in w for w in warn_texts('"BMW" "Malaysia"'))


def test_phrases_straight_and_curly_quotes():
    assert m('"BMW Malaysia"', "Statement from BMW Malaysia today")
    assert not m('"BMW Malaysia"', "Malaysia BMW")
    assert m("“BMW Malaysia”", "BMW Malaysia")
    assert any("Curly quote" in w for w in warn_texts("“BMW Malaysia”"))


def test_operator_glued_to_closing_quote():
    q = '"马来西亚宝马集团"or "ENvision.NEXT"'
    r = parse(q)
    assert r.ok and isinstance(r.ast, Or)
    assert m(q, "the ENvision.NEXT strategy")


def test_wildcard_suffix():
    assert m("Malaysia*", "Malaysian drivers")
    assert m("Malaysia*", "Malaysia")
    assert not m("Malaysia*", "Malay food")
    assert m('"BMW Malaysia*"', "BMW Malaysian unit")


def test_near_between_terms_and_groups():
    q = '"BMW" NEAR/3 Malaysia'
    assert m(q, "BMW enters the Malaysia market")
    assert not m(q, "BMW enters the large and growing Malaysia market")
    assert m(q, "Malaysia welcomes BMW")  # either order
    g = '("X5" OR "X3") NEAR/2 ("Kuala Lumpur" OR Penang)'
    assert m(g, "The X3 launched in Penang")
    assert not m(g, "The X3 launched last week after a long wait in Penang")


def test_near_distance_counts_words_between():
    assert m("a NEAR/0 b", "a b")
    assert not m("a NEAR/0 b", "a x b")
    assert m("a NEAR/1 b", "a x b")


def test_case_sensitive():
    q = "caseSensitive:(MINI)"
    assert m(q, "The new MINI Cooper")
    assert not m(q, "a mini fridge")
    assert m("MINI", "a mini fridge")  # default is case-insensitive
    assert m('caseSensitive:"MINI"', "MINI")


def test_chinese_substring_and_emoji():
    assert m("宝马", "大马宝马集团今天宣布")
    assert m('"大马宝马集团"', "今天大马宝马集团宣布新车")
    assert m('"大马 BMW 集团"', "大马BMW集团发布")
    assert m('"🇲🇾"', "New BMW iX 🇲🇾🔥")
    assert not m("宝马", "奔驰新车")


def test_near_with_chinese_counts_chars_over_two():
    # 6 CJK chars between -> 3 "words"
    q = "宝马 NEAR/3 马来西亚"
    assert m(q, "宝马一二三四五六马来西亚")
    assert not m("宝马 NEAR/2 马来西亚", "宝马一二三四五六七八马来西亚")


def test_malay_text():
    assert m('"Zurich Takaful" AND takaful', "Zurich Takaful Malaysia lancar pelan takaful baharu")
    assert m("kereta NEAR/2 elektrik", "BMW melancarkan kereta elektrik baharu")


def test_comments_ignored():
    q = '!!this is a "comment" with OR (brackets!! BMW'
    r = parse(q)
    assert r.ok
    assert m(q, "BMW")


def test_country_field():
    assert m("BMW AND country:my", "BMW", my=True)
    assert not m("BMW AND country:my", "BMW", my=False)


def test_source_id_ignored_with_warning():
    q = 'BMW AND (country:my OR sourceID:"rss:abc")'
    assert not m(q, "BMW", my=False)
    assert m(q, "BMW", my=True)
    assert any("sourceID" in w for w in warn_texts(q))


def test_errors_have_positions_and_never_crash():
    r = parse("(BMW OR MINI")
    assert not r.ok and r.error.position == 0
    r = parse("BMW OR MINI)")
    assert not r.ok and r.error.position == 11
    r = parse("BMW AND colour:red")
    assert not r.ok and "Unknown field" in r.error.message and r.error.position == 8
    r = parse('"unclosed')
    assert not r.ok and r.error.position == 0
    for bad in ["", "AND", "OR OR", "()", "NEAR/5", "BMW NEAR/ x", "(((", ")))", "!!open", "caseSensitive:(", "x:"]:
        r = parse(bad)
        assert not r.ok, bad
    assert not parse("(" * 5000 + "a" + ")" * 5000).matches(Document("a"))  # deep nesting doesn't crash


def test_duplicate_and_typo_warnings():
    ws = warn_texts('"S 1000 RR" OR "S 1000 RR" OR "BMWM340i"')
    assert any("Duplicate term" in w for w in ws)
    assert any("missing space" in w for w in ws)


# ---------------------------------------------------------------- full searches


def test_both_searches_parse():
    for q in (BMW, ZURICH):
        r = parse(q)
        assert r.ok, r.error


def test_bmw_known_issues_are_warnings():
    ws = " | ".join(warn_texts(BMW))
    assert "Curly quote" in ws
    assert "No operator before 'MINI Countryman'" in ws
    assert "BMWM340i" in ws
    assert "Lower-case operator 'or'" in ws
    assert "Lower-case operator 'near/10'" in ws
    assert "Duplicate term '大马宝马集团'" in ws
    assert "Duplicate term 'S 1000 RR'" in ws
    assert "sourceID" in ws


def test_bmw_top_level_structure():
    ast = parse(BMW).ast
    # (block1 OR (country group NEAR/10 Malaysia terms) OR language group) AND (country:my OR sourceID ...)
    assert isinstance(ast, And) and len(ast.children) == 2
    main, location = ast.children
    assert isinstance(main, Or) and len(main.children) == 3
    block1, country_linked, language_linked = main.children
    assert isinstance(block1, Or) and len(block1.children) == 15
    assert isinstance(country_linked, Near) and country_linked.distance == 10
    assert isinstance(country_linked.left, Or) and len(country_linked.left.children) == 4
    assert isinstance(country_linked.right, Or)
    assert isinstance(language_linked, Or) and len(language_linked.children) == 4
    assert isinstance(location, Or)
    assert isinstance(location.children[0], Field) and location.children[0].name == "country"
    assert [c.name for c in location.children[1:]] == ["sourceID", "sourceID"]


def test_zurich_top_level_structure():
    ast = parse(ZURICH).ast
    assert isinstance(ast, Not)
    assert isinstance(ast.left, Or) and len(ast.left.children) == 4
    assert isinstance(ast.right, Or) and len(ast.right.children) == 9


BMW_CASES = [
    # (text, is_malaysian_source, should_match)
    ("BMW Group Malaysia launches the new iX3 at its Kuala Lumpur showroom", True, True),
    ("大马宝马集团今天宣布推出全新电动车", True, True),
    ("The BMW X5 xDrive50e officially arrives in Malaysia with a lower price", True, True),
    ("Linnet Yew, a spokesperson for BMW, spoke at the event", True, True),
    ("Owners complain about BMW recall notices in M'sia", True, True),
    ("MINI Malaysia opens a new flagship showroom in Penang", True, True),
    ("Review: the new 5 Series is the best BMW sedan yet", True, True),
    ("BMW iX launch day 🇲🇾 crowd was huge", True, True),
    ("BMW Motorrad Malaysia unveils the R 1300 GS", True, True),
    ("Tan Ju-Leen drove the new MINI Aceman around town", True, True),
    ("BMW Group Malaysia launches the new iX3", False, False),  # not a Malaysian source
    ("The BMW X5 arrives in Malaysia", False, False),
    ("Malaysia weather: heavy rain expected in Klang Valley", True, False),
    ("Tan Ju-Leen bought a mini fridge for the office", True, False),  # caseSensitive MINI
    ("For rent: BMW 320i, daily rates available", True, False),
    ("The 5 Series of lectures covers economics, history, science, art, music, sport, politics, culture, law, medicine, "
     "engineering, design, writing, drama, film, poetry and finally a session on BMW", True, False),
    ("Zurich Takaful launches new plan", True, False),
    ("Mercedes-Benz Malaysia reports record sales", True, False),
]


@pytest.mark.parametrize("text,my,expected", BMW_CASES)
def test_bmw_search_samples(text, my, expected):
    assert parse(BMW).matches(Document(text, my)) is expected


ZURICH_CASES = [
    ("Zurich Malaysia launches Z Buddy for young drivers", True),
    ("Zurich Takaful introduces a new family plan", True),
    ("Zurich expands its agency force in Malaysia", True),
    ("Bank Negara approves Zurich licence transfer", True),
    ("Zurich EduMax helps parents plan education costs", True),
    ("Junior Cho said the insurance industry must embrace digital channels", True),
    ("ZGIMB reports higher gross written premiums", True),
    ("Zürich General Takaful Malaysia names new CEO", True),
    ("zurich malaysia partners with local NGO", True),
    ("Care For What Matters campaign returns this Raya", True),
    ("Malaysia Airlines adds flights to Zurich Airport", False),
    ("FC Zürich beat Malaysian side in friendly", False),
    ("Zurich Classic golf: Malaysian golfer makes the cut", False),
    ("Zurich Insurance Group global profits rise", False),
    ("Malaysian tourists flock to Lake Zurich", False),
    ("Teresa Wong wins televised cooking show", False),
    ("Zurich hosts a meeting on climate, trade, banking, travel, tourism, food, culture, security and finally Malaysia", False),
    ("Holiday in Zurich, Switzerland, for Malaysian families", False),
    ("The Swiss city of Zurich hosts a conference", False),
    ("Takaful industry grows 8% this year", False),
]


@pytest.mark.parametrize("text,expected", ZURICH_CASES)
def test_zurich_search_samples(text, expected):
    assert parse(ZURICH).matches(Document(text, True)) is expected
