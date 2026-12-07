"""All configuration comes from environment variables (Vercel project settings).
Never log secret values."""
import os

DATABASE_URL = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")
BRIGHTDATA_API_KEY = os.environ.get("BRIGHTDATA_API_KEY")
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY")
GOOGLE_SERVICE_ACCOUNT_JSON = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
GOOGLE_SHARED_DRIVE_ID = os.environ.get("GOOGLE_SHARED_DRIVE_ID")
CRON_SECRET = os.environ.get("CRON_SECRET")
APP_PASSWORD = os.environ.get("APP_PASSWORD")  # optional HTTP basic auth for the whole app

FILTER_MODEL = os.environ.get("FILTER_MODEL", "claude-haiku-5-5")
BRIEF_MODEL = os.environ.get("BRIEF_MODEL", "claude-sonnet-5-5")

# Spend caps (hackathon)
CAP_BRIGHTDATA_RECORDS = int(os.environ.get("CAP_BRIGHTDATA_RECORDS", "5000"))
CAP_ANTHROPIC_USD = float(os.environ.get("CAP_ANTHROPIC_USD", "30"))
CAP_YOUTUBE_UNITS_PER_DAY = int(os.environ.get("CAP_YOUTUBE_UNITS_PER_DAY", "9000"))  # free quota is 10,000

# Bright Data dataset IDs (from the Scraper Library; verify in the Bright Data control panel)
BD_DATASET_FACEBOOK_POSTS = os.environ.get("BD_DATASET_FACEBOOK_POSTS", "gd_lkaxegm826bjpoo9m5")
BD_DATASET_INSTAGRAM_POSTS = os.environ.get("BD_DATASET_INSTAGRAM_POSTS", "gd_lk5ns7kz21pck8jpis")
BD_DATASET_TIKTOK_POSTS = os.environ.get("BD_DATASET_TIKTOK_POSTS", "gd_lu702nij2f790tmv9h")
BD_POSTS_PER_PROFILE = int(os.environ.get("BD_POSTS_PER_PROFILE", "10"))
# Bright Data Web Unlocker (website scraping through Malaysian IPs). Optional: name of a Web Unlocker zone.
BRIGHTDATA_UNLOCKER_ZONE = os.environ.get("BRIGHTDATA_UNLOCKER_ZONE", "website_scrape")  # zone name, not a secret
CAP_UNLOCKER_REQUESTS = int(os.environ.get("CAP_UNLOCKER_REQUESTS", "2000"))  # ~USD 3 at USD 1.50 per 1,000
UNLOCKER_USD_PER_REQUEST = 0.0015

# Seconds a single job may run before it stops and leaves the rest for the next run
JOB_TIME_BUDGET = int(os.environ.get("JOB_TIME_BUDGET", "240"))


def status():
    """Which integrations are configured (booleans only, never values)."""
    return {
        "DATABASE_URL": bool(DATABASE_URL),
        "ANTHROPIC_API_KEY": bool(ANTHROPIC_API_KEY),
        "BRIGHTDATA_API_KEY": bool(BRIGHTDATA_API_KEY),
        "YOUTUBE_API_KEY": bool(YOUTUBE_API_KEY),
        "GOOGLE_SERVICE_ACCOUNT_JSON": bool(GOOGLE_SERVICE_ACCOUNT_JSON),
        "GOOGLE_SHARED_DRIVE_ID": bool(GOOGLE_SHARED_DRIVE_ID),
        "BRIGHTDATA_UNLOCKER_ZONE": bool(BRIGHTDATA_UNLOCKER_ZONE),
        "CRON_SECRET": bool(CRON_SECRET),
        "APP_PASSWORD": bool(APP_PASSWORD),
    }
