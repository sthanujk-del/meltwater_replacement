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
# Echo v3 providers
APIFY_TOKEN = os.environ.get("APIFY_TOKEN")
SERPER_API_KEY = os.environ.get("SERPER_API_KEY")
JINA_API_KEY = os.environ.get("JINA_API_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
BLOB_READ_WRITE_TOKEN = os.environ.get("BLOB_READ_WRITE_TOKEN")
TEST_MODE = os.environ.get("TEST_MODE", "1") == "1"
GOOGLE_OAUTH_CLIENT_ID = os.environ.get("GOOGLE_OAUTH_CLIENT_ID")
GOOGLE_OAUTH_CLIENT_SECRET = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET")
GOOGLE_OAUTH_REFRESH_TOKEN = os.environ.get("GOOGLE_OAUTH_REFRESH_TOKEN")
GOOGLE_DRIVE_FOLDER_ID = os.environ.get("GOOGLE_DRIVE_FOLDER_ID")
# v3 caps (TEST_MODE). Bright Data is disabled in v3.
CAP_APIFY_USD = float(os.environ.get("CAP_APIFY_USD", "10"))
CAP_SERPER_QUERIES = int(os.environ.get("CAP_SERPER_QUERIES", "300"))
CAP_JINA_REQUESTS = int(os.environ.get("CAP_JINA_REQUESTS", "5000"))
BRIGHTDATA_DISABLED = os.environ.get("BRIGHTDATA_ENABLED", "0") != "1"
APP_PASSWORD = os.environ.get("APP_PASSWORD")  # optional HTTP basic auth for the whole app

FILTER_MODEL = os.environ.get("FILTER_MODEL", "claude-haiku-5-5")
BRIEF_MODEL = os.environ.get("BRIEF_MODEL", "claude-sonnet-5-5")

# Spend caps (hackathon)
CAP_BRIGHTDATA_RECORDS = int(os.environ.get("CAP_BRIGHTDATA_RECORDS", "5000"))
CAP_ANTHROPIC_USD = float(os.environ.get("CAP_ANTHROPIC_USD", "20"))  # v3: USD 20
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
        "APIFY_TOKEN": bool(APIFY_TOKEN),
        "SERPER_API_KEY": bool(SERPER_API_KEY),
        "JINA_API_KEY": bool(JINA_API_KEY),
        "GEMINI_API_KEY": bool(GEMINI_API_KEY),
        "BLOB_READ_WRITE_TOKEN": bool(BLOB_READ_WRITE_TOKEN),
        "TEST_MODE": TEST_MODE,
        "GOOGLE_OAUTH (client+secret+refresh+folder)": bool(GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET
                                                            and GOOGLE_OAUTH_REFRESH_TOKEN and GOOGLE_DRIVE_FOLDER_ID),
        "APP_PASSWORD": bool(APP_PASSWORD),
    }
