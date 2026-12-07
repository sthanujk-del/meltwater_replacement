"""xlsx media-list import (spec 9.1)."""
from __future__ import annotations

from . import medialist as ml

SKIP_FILLS = {"FFFFFF00": "not found", "FFFF0000": "no longer in publication", "FFC00000": "no longer in publication",
              "theme2:-0.5": "repeated"}
PERSONAL_FILL = "theme9:0.0"
TAB_BEAT = {"lifestyle (mags)": ("lifestyle", "digital_news"), "lifestyle (online)": ("lifestyle", "digital_news"),
            "auto": ("auto", "motoring"), "lifestyle (newspaper)": ("lifestyle", "newspaper"),
            "business": ("business", "business"), "tv & broadcast": ("broadcast", "broadcaster"),
            "tech": ("tech", "tech_lifestyle")}
LANGS = {"ENGLISH": "en", "MALAY": "ms", "CHINESE": "zh", "TAMIL": "ta"}
COLS = {"WEBSITE": "website", "FACEBOOK": "facebook", "INSTAGRAM": "instagram", "INSTRAGRAM": "instagram",
        "X": "x", "YOUTUBE": "youtube", "TIKTOK": "tiktok"}


def _fill(c):
    if not c.fill or c.fill.fill_type != "solid":
        return None
    fc = c.fill.fgColor
    if fc.type == "rgb":
        return fc.rgb
    if fc.type == "theme":
        return f"theme{fc.theme}:{round(fc.tint, 2)}"
    return None


def import_xlsx(path):
    import openpyxl
    wb = openpyxl.load_workbook(path)
    stats = {"outlets_new": 0, "outlets_matched": 0, "domains": 0, "handles": 0, "skipped": 0, "skip_reasons": {}}
    for ws in wb.worksheets:
        beat, typ = TAB_BEAT.get(ws.title.strip().lower(), ("news", "digital_news"))
        hdr_row, colmap, name_col = None, {}, None
        for row in ws.iter_rows():
            vals = [str(c.value).strip().upper() if c.value is not None else "" for c in row]
            if "FACEBOOK" in vals:
                hdr_row = row[0].row
                for i, v in enumerate(vals):
                    if v in COLS:
                        colmap.setdefault(COLS[v], []).append(i)
                name_col = colmap["website"][0] - 1
                break
        if hdr_row is None:
            continue
        lang = None
        for row in ws.iter_rows(min_row=hdr_row + 1):
            a = str(row[0].value).strip().upper() if row[0].value is not None else ""
            if a == "LEGEND":
                break
            if a in LANGS:
                lang = LANGS[a]
            name_cell = row[name_col] if name_col < len(row) else None
            name = str(name_cell.value).split("\n")[0].strip() if name_cell is not None and name_cell.value else ""
            if not name or name.upper() in ("MEDIA", "PUBLICATION", "NO.") or name == "\xa0":
                continue
            web_val = row[colmap["website"][0]].value if colmap["website"][0] < len(row) else None
            if str(web_val or "").strip().upper() == "WEBSITE":
                continue  # repeated sub-header
            fill = _fill(name_cell)
            if fill in SKIP_FILLS:
                stats["skipped"] += 1
                stats["skip_reasons"][SKIP_FILLS[fill]] = stats["skip_reasons"].get(SKIP_FILLS[fill], 0) + 1
                continue
            links = [row[ci].value for cols in colmap.values() for ci in cols if ci < len(row)]
            if not any(v and str(v).strip() not in ("—", "-") for v in links):
                stats["skipped"] += 1  # section labels such as "Podcasts" and outlets with no website or accounts
                stats["skip_reasons"]["no links"] = stats["skip_reasons"].get("no links", 0) + 1
                continue
            row_typ = "journalist" if fill == PERSONAL_FILL else typ
            dom, section = ml.split_website(web_val)
            oid, created = ml.upsert_outlet(name=name, type=row_typ, website=dom, section=section, tier=2,
                                            language=lang, beat=beat, source="xlsx")
            stats["outlets_new" if created else "outlets_matched"] += 1
            if dom:
                stats["domains"] += 1
            for plat in ("facebook", "instagram", "x", "youtube", "tiktok"):
                for ci in colmap.get(plat, []):
                    v = row[ci].value if ci < len(row) else None
                    h = ml.handle_from_url(plat, v)
                    if h:
                        # TikTok handles were checked against live profiles (spec 9.1); others unverified
                        ml.set_handle(oid, plat, h, verified=(plat == "tiktok"))
                        stats["handles"] += 1
                        break
    ml.lookup_cache_clear()
    return stats
