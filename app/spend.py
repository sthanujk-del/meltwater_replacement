"""Single spend guard for every paid call (Anthropic, Bright Data, YouTube quota)."""
from . import config
from .db import q1, x


class SpendCapExceeded(Exception):
    pass


ANTHROPIC_PRICES = {  # USD per 1M tokens: (input, output)
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}


def used(provider):
    if provider == "youtube":
        # YouTube quota resets at midnight Pacific time
        row = q1("""SELECT COALESCE(SUM(units),0) AS u, COALESCE(SUM(est_cost_usd),0) AS c FROM spend_log
                    WHERE provider='youtube'
                      AND created_at >= (date_trunc('day', now() AT TIME ZONE 'America/Los_Angeles')
                                         AT TIME ZONE 'America/Los_Angeles')""")
    else:
        row = q1("SELECT COALESCE(SUM(units),0) AS u, COALESCE(SUM(est_cost_usd),0) AS c FROM spend_log WHERE provider=%s",
                 (provider,))
    return float(row["u"]), float(row["c"])


def caps():
    return {
        "anthropic": {"unit": "USD", "cap": config.CAP_ANTHROPIC_USD, "period": "total"},
        "brightdata": {"unit": "records", "cap": config.CAP_BRIGHTDATA_RECORDS, "period": "total"},
        "youtube": {"unit": "quota units", "cap": config.CAP_YOUTUBE_UNITS_PER_DAY, "period": "today (PT)"},
        "apify": {"unit": "USD", "cap": config.CAP_APIFY_USD, "period": "total"},
        "serper": {"unit": "queries", "cap": config.CAP_SERPER_QUERIES, "period": "total"},
        "jina": {"unit": "pages", "cap": config.CAP_JINA_REQUESTS, "period": "total"},
        "gemini": {"unit": "calls", "cap": 10**9, "period": "free tier; stops on 429"},
        "unlocker": {"unit": "web pages", "cap": config.CAP_UNLOCKER_REQUESTS, "period": "total"},
    }


def remaining(provider):
    units, cost = used(provider)
    cap = caps()[provider]["cap"]
    spent = cost if provider in USD_PROVIDERS else units
    return max(0.0, cap - spent)


def summary():
    out = []
    for p, c in caps().items():
        units, cost = used(p)
        spent = cost if p in USD_PROVIDERS else units
        out.append({"provider": p, **c, "spent": round(spent, 4), "remaining": round(max(0, c["cap"] - spent), 4),
                    "pct": min(100, round(100 * spent / c["cap"], 1)) if c["cap"] else 100,
                    "disabled": p in DISABLED and config.BRIGHTDATA_DISABLED,
                    "uncapped": c["cap"] >= 10**9})
    return out


USD_PROVIDERS = ("anthropic", "apify")
DISABLED = {"brightdata": "Bright Data is disabled in v3 (set BRIGHTDATA_ENABLED=1 to re-enable)",
            "unlocker": "Bright Data is disabled in v3 (set BRIGHTDATA_ENABLED=1 to re-enable)"}


def guard(provider, needed):
    """Raise SpendCapExceeded unless `needed` more units (USD for anthropic/apify) fit under the cap."""
    if provider in DISABLED and config.BRIGHTDATA_DISABLED:
        raise SpendCapExceeded(DISABLED[provider])
    left = remaining(provider)
    if needed > left:
        raise SpendCapExceeded(f"{provider} cap reached: need {needed}, {left:.4f} left")
    return left


def record(provider, units, est_cost_usd=0.0, note=None):
    x("INSERT INTO spend_log (provider, units, est_cost_usd, note) VALUES (%s,%s,%s,%s)",
      (provider, units, est_cost_usd, note))


def anthropic_cost(model, usage):
    pin, pout = ANTHROPIC_PRICES.get(model, (4.0, 20.0))
    inp = getattr(usage, "input_tokens", 0) or 0
    out = getattr(usage, "output_tokens", 0) or 0
    cw = getattr(usage, "cache_creation_input_tokens", 0) or 0
    cr = getattr(usage, "cache_read_input_tokens", 0) or 0
    return (inp * pin + cw * pin * 1.25 + cr * pin * 0.1 + out * pout) / 1_000_000
