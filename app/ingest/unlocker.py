"""Bright Data Web Unlocker: fetch a web page through Bright Data (Malaysian IP, anti-bot handling) for sites
that block cloud servers (e.g. carlist.my returns 403, piston.my times out from Vercel).
Uses the same BRIGHTDATA_API_KEY plus a Web Unlocker zone name in BRIGHTDATA_UNLOCKER_ZONE.
Every call goes through the spend guard (provider 'unlocker', one unit per page)."""
from __future__ import annotations

import httpx

from .. import config, spend

ENDPOINT = "https://api.brightdata.com/request"


def enabled() -> bool:
    return bool(config.BRIGHTDATA_API_KEY and config.BRIGHTDATA_UNLOCKER_ZONE)


def fetch(url: str, country: str = "my", timeout: float = 60) -> str:
    """Return the page body as text. Raises on failure or when the cap is reached."""
    if not enabled():
        raise RuntimeError("Web Unlocker not configured (set BRIGHTDATA_UNLOCKER_ZONE)")
    spend.guard("unlocker", 1)
    r = httpx.post(ENDPOINT, timeout=timeout,
                   headers={"Authorization": f"Bearer {config.BRIGHTDATA_API_KEY}"},
                   json={"zone": config.BRIGHTDATA_UNLOCKER_ZONE, "url": url, "format": "raw", "country": country})
    ok = r.status_code == 200
    # Bright Data bills successful requests only; record failures with zero cost so they still show up
    spend.record("unlocker", 1 if ok else 0, config.UNLOCKER_USD_PER_REQUEST if ok else 0.0, note=url[:200])
    if not ok:
        # surface Bright Data's own reason (body / x-brd-err headers) so a misconfigured zone is obvious
        reason = " ".join(f"{k}={v}" for k, v in r.headers.items() if k.lower().startswith("x-brd-err")) or ""
        raise RuntimeError(f"Bright Data Web Unlocker {r.status_code}: {r.text[:200].strip()} {reason}".strip())
    return r.text
