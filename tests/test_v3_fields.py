from pathlib import Path

from app import windows
from app.boolean.engine import Document, parse

SEED = Path(__file__).resolve().parent.parent / "app" / "seed_data"


def test_v2_searches_parse():
    for f in ("bmw_v2.bool", "zurich_v2.bool"):
        r = parse((SEED / f).read_text(encoding="utf-8"))
        assert r.ok, (f, r.error)


def test_source_medialist_and_slug():
    r = parse('"BMW i3" AND source:medialist')
    assert r.ok
    assert r.matches(Document("The new BMW i3 drive", on_medialist=True))
    assert not r.matches(Document("The new BMW i3 drive", on_medialist=False))
    r2 = parse('"BMW" AND source:paultan')
    assert r2.matches(Document("BMW news", outlet_slug="paultan"))
    assert not r2.matches(Document("BMW news", outlet_slug="carlist"))


def test_platform_field():
    r = parse('BMW AND platform:(instagram OR tiktok)')
    assert r.ok, r.error
    assert r.matches(Document("BMW reel", platform="instagram"))
    assert not r.matches(Document("BMW reel", platform="facebook"))


def test_country_my_includes_medialist():
    r = parse('BMW AND country:my')
    assert r.matches(Document("BMW", on_medialist=True))


def test_v2_matches_i3_v1_does_not():
    v1 = parse((SEED / "bmw_company.bool").read_text(encoding="utf-8"))
    v2 = parse((SEED / "bmw_v2.bool").read_text(encoding="utf-8"))
    d = Document("First drive: the new BMW i3 50 xDrive in Marseille, for Malaysia buyers", True)
    assert v2.matches(d)
    assert not v1.matches(d)


def test_mention_window_reaches_late_paragraph():
    filler = "\n\n".join(f"Paragraph {i} about the insurance market in general terms." * 3 for i in range(15))
    body = filler + "\n\nZurich Malaysia CEO Junior Cho said MediAsas is a positive step."
    out = windows.build({"title": "Insurers react", "body": body},
                        {"slug": "zurich", "name": "Zurich Malaysia", "spokespeople": ["Junior Cho"]}, ())
    assert "Junior Cho said MediAsas" in out
    assert len(out) <= windows.MAX_CHARS + 200
