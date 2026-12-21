from os import getenv

from dotenv import load_dotenv

load_dotenv()
BOT_TOKEN: str = getenv("BOT_TOKEN", "MISSING")
BOT_PREFIX: str = getenv("BOT_PREFIX", "!")
OWNER_ID: str = getenv("OWNER_ID", "0")
TESTING_GUILD_ID: str = getenv("TESTING_GUILD_ID", "0")
HOME_GUILD_ID: str = getenv("HOME_GUILD_ID", "0")
ERROR_LOG_ID: str = getenv("ERROR_LOG_ID", "0")
SUPPORT_SERVER_URL: str = getenv("SUPPORT_SERVER_URL", "")
DB_NAME: str = getenv("DB_NAME", "MISSING")
DB_URL: str = getenv("DB_URL", "MISSING")
YOUTUBE_API_KEY: str = getenv("YOUTUBE_API_KEY", "")
