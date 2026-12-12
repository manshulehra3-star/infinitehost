"""SQLite storage for INFINITE CORE; keeps the original bot schema compatible."""
import sqlite3
from config import DB_PATH

conn = sqlite3.connect(DB_PATH, timeout=30)
conn.row_factory = sqlite3.Row
conn.execute("PRAGMA journal_mode=WAL")
conn.execute("PRAGMA foreign_keys=ON")
conn.execute("PRAGMA busy_timeout=30000")


def db(sql: str, params: tuple = (), fetch: str = "none"):
    cur = conn.execute(sql, params)
    conn.commit()
    if fetch == "one":
        return cur.fetchone()
    if fetch == "all":
        return cur.fetchall()
    return cur.lastrowid


def init_db():
    statements = [
        "CREATE TABLE IF NOT EXISTS settings (guild_id INTEGER, key TEXT, value TEXT, PRIMARY KEY(guild_id,key))",
        "CREATE TABLE IF NOT EXISTS tickets (channel_id INTEGER PRIMARY KEY, guild_id INTEGER, opener_id INTEGER, claimed_by INTEGER DEFAULT 0, status TEXT DEFAULT 'open', created_at INTEGER)",
        "CREATE TABLE IF NOT EXISTS reviews (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, user_id INTEGER, stars INTEGER, comment TEXT, reply TEXT DEFAULT '', created_at INTEGER, channel_id INTEGER DEFAULT 0, message_id INTEGER DEFAULT 0)",
        "CREATE TABLE IF NOT EXISTS warnings (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, user_id INTEGER, moderator_id INTEGER, reason TEXT, created_at INTEGER)",
        "CREATE TABLE IF NOT EXISTS economy (guild_id INTEGER, user_id INTEGER, wallet INTEGER DEFAULT 0, bank INTEGER DEFAULT 0, daily_at INTEGER DEFAULT 0, PRIMARY KEY(guild_id,user_id))",
        "CREATE TABLE IF NOT EXISTS shop_items (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, name TEXT, price INTEGER, stock INTEGER DEFAULT -1, description TEXT DEFAULT '')",
        "CREATE TABLE IF NOT EXISTS levels (guild_id INTEGER, user_id INTEGER, xp INTEGER DEFAULT 0, level INTEGER DEFAULT 0, PRIMARY KEY(guild_id,user_id))",
        "CREATE TABLE IF NOT EXISTS invite_counts (guild_id INTEGER, user_id INTEGER, uses INTEGER DEFAULT 0, bonus INTEGER DEFAULT 0, PRIMARY KEY(guild_id,user_id))",
        "CREATE TABLE IF NOT EXISTS payments (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, user_id INTEGER, amount REAL, method TEXT, status TEXT DEFAULT 'awaiting_screenshot', screenshot_url TEXT DEFAULT '', created_at INTEGER, reviewed_by INTEGER DEFAULT 0, review_message_id INTEGER DEFAULT 0)",
        "CREATE TABLE IF NOT EXISTS giveaways (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, channel_id INTEGER, message_id INTEGER, host_id INTEGER, prize TEXT, end_at INTEGER, status TEXT DEFAULT 'active', paused_remaining INTEGER DEFAULT 0)",
        "CREATE TABLE IF NOT EXISTS giveaway_entries (giveaway_id INTEGER, user_id INTEGER, PRIMARY KEY(giveaway_id,user_id))",
        "CREATE TABLE IF NOT EXISTS invite_rewards (guild_id INTEGER, uses INTEGER, role_id INTEGER, PRIMARY KEY(guild_id,uses))",
        "CREATE TABLE IF NOT EXISTS ai_respect (guild_id INTEGER, user_id INTEGER, PRIMARY KEY(guild_id,user_id))",
        "CREATE TABLE IF NOT EXISTS ai_history (guild_id INTEGER, channel_id INTEGER, user_id INTEGER, role TEXT, content TEXT, created_at INTEGER)",
        "CREATE TABLE IF NOT EXISTS ops_tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, title TEXT NOT NULL, details TEXT DEFAULT '', assigned_to INTEGER NOT NULL, created_by INTEGER NOT NULL, priority TEXT NOT NULL DEFAULT 'normal', status TEXT NOT NULL DEFAULT 'open', created_at INTEGER NOT NULL, completed_at INTEGER DEFAULT 0)",
        "CREATE TABLE IF NOT EXISTS ops_schedules (guild_id INTEGER PRIMARY KEY, daily_report_time TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, updated_at INTEGER NOT NULL)",
        "CREATE TABLE IF NOT EXISTS customer_records (guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, priority TEXT NOT NULL DEFAULT 'normal', risk_status TEXT NOT NULL DEFAULT 'clear', updated_by INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL, PRIMARY KEY(guild_id,user_id))",
        "CREATE TABLE IF NOT EXISTS customer_notes (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, kind TEXT NOT NULL, content TEXT NOT NULL, created_by INTEGER NOT NULL, created_at INTEGER NOT NULL)",
        "CREATE TABLE IF NOT EXISTS customer_followups (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, note TEXT NOT NULL, created_by INTEGER NOT NULL, created_at INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending')",
    ]
    for statement in statements:
        conn.execute(statement)
    review_columns = {row[1] for row in conn.execute("PRAGMA table_info(reviews)").fetchall()}
    if "channel_id" not in review_columns:
        conn.execute("ALTER TABLE reviews ADD COLUMN channel_id INTEGER DEFAULT 0")
    if "message_id" not in review_columns:
        conn.execute("ALTER TABLE reviews ADD COLUMN message_id INTEGER DEFAULT 0")
    conn.commit()


def setting(guild_id: int, key: str, default=None):
    row = db("SELECT value FROM settings WHERE guild_id=? AND key=?", (guild_id, key), "one")
    return row["value"] if row else default


def set_setting(guild_id: int, key: str, value: str):
    db("INSERT INTO settings(guild_id,key,value) VALUES(?,?,?) ON CONFLICT(guild_id,key) DO UPDATE SET value=excluded.value",
       (guild_id, key, str(value)))
