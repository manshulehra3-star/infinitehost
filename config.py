"""Central configuration for INFINITE CORE. Secrets stay in .env, never commit them."""
from pathlib import Path
import os
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "0") or 0)
PREFIX = os.getenv("BOT_PREFIX", "!") or "!"
BOT_STATUS = os.getenv("BOT_STATUS", "Helping your server | !help")
EMBED_COLOR = int(os.getenv("EMBED_COLOR", "0x3498DB"), 16)
DB_PATH = BASE_DIR / os.getenv("DATABASE_FILE", "data/infinitehost.db")
ASSET_DIR = BASE_DIR / "data" / "assets"
QR_PATH = ASSET_DIR / "payment_qr.png"
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

DB_PATH.parent.mkdir(parents=True, exist_ok=True)
ASSET_DIR.mkdir(parents=True, exist_ok=True)
