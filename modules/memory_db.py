import sqlite3
import os
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(__file__), "..", "jarvis_memory.db")


def init_db():
    """Initializes SQLite tables for chat logs, preferences, and reminders."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    # 1. Chat Logs Table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS chat_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            sender TEXT,
            message TEXT
        )
    """)

    # 2. User Preferences Table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS preferences (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)

    # 3. Reminders Table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reminder_text TEXT,
            status TEXT DEFAULT 'pending'
        )
    """)

    conn.commit()
    conn.close()


def log_interaction(sender: str, message: str):
    """Saves a single conversation entry."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO chat_logs (timestamp, sender, message) VALUES (?, ?, ?)",
        (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), sender, message)
    )
    conn.commit()
    conn.close()


def set_preference(key: str, value: str):
    """Saves or updates a user preference key-value pair."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "INSERT OR REPLACE INTO preferences (key, value) VALUES (?, ?)",
        (key.lower(), value)
    )
    conn.commit()
    conn.close()


def get_preference(key: str) -> str | None:
    """Fetches a saved preference by key."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT value FROM preferences WHERE key = ?", (key.lower(),))
    row = cursor.fetchone()
    conn.close()
    return row[0] if row else None


def add_reminder(text: str):
    """Adds a new pending reminder."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("INSERT INTO reminders (reminder_text) VALUES (?)", (text,))
    conn.commit()
    conn.close()


def get_pending_reminders() -> list[str]:
    """Retrieves active reminders."""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT reminder_text FROM reminders WHERE status = 'pending'")
    rows = cursor.fetchall()
    conn.close()
    return [r[0] for r in rows]


# Initialize schema on file import
init_db()
