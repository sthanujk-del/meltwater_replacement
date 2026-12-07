"""v3 seeds (spec 11): Company search v1 (history) + v2 (active) per account, campaign and issue searches,
key messages, spokespeople, competitors. Idempotent."""
from __future__ import annotations

from pathlib import Path

from .db import q, q1, x

D = Path(__file__).parent / "seed_data"

CAMPAIGN_BMW = ('("BMW i3" OR "i3 50" OR "BMW M350" OR "M350" OR "Neue Klasse" OR "BMW iX4" OR "iX4" OR "new 3 Series" '
                'OR "3 Series baharu" OR "全新3系" OR "宝马i3" OR "Marseille" OR "Aix-en-Provence")\n'
                'AND source:medialist\n'
                'NOT ("BMW Motorrad" OR Motorrad OR "battery recycling" OR Denza OR "i3s" OR "i3 L")')
ISSUE_ZURICH = '("MediAsas" OR "Medi Asas" OR "MediAsas plan")\nAND ("Zurich" OR "Junior Cho" OR "苏黎世")'

ACCOUNT_META = {
    "bmw": {
        "competitors": ["Mercedes-Benz", "Audi", "Porsche", "BYD", "Denza", "Volvo", "Tesla", "Zeekr"],
        "spokespeople": ["Sashi Ambi", "Sashi Ambihaipahan", "Benjamin Nagel", "Matthias Schlesiger", "Linnet Yew",
                         "David Kim", "Tan Ju-Leen", "Florian Kuenstner"],
        "key_messages": ["Neue Klasse marks a new era for BMW", "BMW leads premium electrification in Malaysia",
                         "Locally assembled in Kulim/Kedah for Malaysia", "Premium ownership and aftersales experience",
                         "The new BMW i3 and M350 (3 Series) redefine the sports sedan"],
    },
    "zurich": {
        "competitors": ["Allianz", "Etiqa", "AIA", "Great Eastern", "Prudential", "Takaful Malaysia", "Tokio Marine",
                        "Generali", "MSIG"],
        "spokespeople": ["Junior Cho", "Pauline Teoh", "Nur Fatihah Mustafa", "Shamsul Azman", "Teo Mye Lene",
                         "Anthony Seeto", "Randhir Singh", "Teresa Wong", "Evelyn Ng", "Ally Robertson", "Foo Chuen Hou",
                         "Erin Hwang"],
        "key_messages": ["Ready For Every Change: protection that adapts to life's changes",
                         "Care For What Matters", "Zurich supports wider access to health protection (MediAsas)",
                         "Customer-centric products such as Travel Guard Pro", "Critical illness protection awareness"],
    },
}


def _new_version(s, text, note, user="seed-v3"):
    v = s["version"] + 1
    x("UPDATE searches SET query_text=%s, version=%s, updated_at=now(), updated_by=%s, is_active=TRUE WHERE id=%s",
      (text, v, user, s["id"]))
    x("INSERT INTO search_versions (search_id, version, query_text, created_by, note) VALUES (%s,%s,%s,%s,%s)",
      (s["id"], v, text, user, note))


def _ensure(account_id, name, category, text, note):
    s = q1("SELECT * FROM searches WHERE account_id=%s AND name=%s", (account_id, name))
    if not s:
        s = q1("""INSERT INTO searches (account_id, name, category, query_text, updated_by)
                  VALUES (%s,%s,%s,%s,'seed-v3') RETURNING *""", (account_id, name, category, text))
        x("INSERT INTO search_versions (search_id, version, query_text, created_by, note) VALUES (%s,1,%s,'seed-v3',%s)",
          (s["id"], text, note))
        return s["id"], True
    return s["id"], False


def seed_v3():
    from . import matching
    out = {}
    for slug, v2file in (("bmw", "bmw_v2.bool"), ("zurich", "zurich_v2.bool")):
        a = q1("SELECT * FROM accounts WHERE slug=%s", (slug,))
        if not a:
            continue
        meta = ACCOUNT_META[slug]
        x("UPDATE accounts SET competitors=%s, spokespeople=%s, key_messages=%s WHERE id=%s",
          (meta["competitors"], meta["spokespeople"], meta["key_messages"], a["id"]))
        comp = q1("SELECT * FROM searches WHERE account_id=%s AND category='company' AND name='Company'", (a["id"],))
        v2 = (D / v2file).read_text().strip("\n")
        if comp and not q1("SELECT 1 FROM search_versions WHERE search_id=%s AND note='v2 (spec 11)'", (comp["id"],)):
            _new_version(comp, v2, "v2 (spec 11)")
            matching.rerun_search(comp["id"])
            out[f"{slug}_company"] = "v2 saved"
    bmw = q1("SELECT id FROM accounts WHERE slug='bmw'")
    zur = q1("SELECT id FROM accounts WHERE slug='zurich'")
    if bmw:
        sid, new = _ensure(bmw["id"], "Neue Klasse 3 Series media drive (France, Oct 2026)", "campaign", CAMPAIGN_BMW,
                           "Scenario A campaign search (spec 11.3)")
        if new:
            matching.rerun_search(sid)
        out["bmw_campaign"] = sid
    if zur:
        sid, new = _ensure(zur["id"], "MediAsas commentary", "issues", ISSUE_ZURICH, "Scenario B issue search (spec 11.3)")
        if new:
            matching.rerun_search(sid)
        out["zurich_issue"] = sid
    # the v2 targeted UM test search stays for reference but is not part of the dashboards
    x("UPDATE searches SET is_active=FALSE WHERE name LIKE 'Test:%%'")
    out["searches"] = q("SELECT a.slug, s.name, s.version, s.is_active FROM searches s JOIN accounts a ON a.id=s.account_id")
    return out
