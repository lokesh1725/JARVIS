"""JARVIS SQLite Memory Database.

Handles persistent storage of user preferences, conversation history,
frequently used applications, and project information.

Does NOT store passwords, API keys, or sensitive authentication information.
"""

import sqlite3
import logging
import json
from typing import Dict, Any, List, Optional
from pathlib import Path
import datetime as dt

logger = logging.getLogger(__name__)


class MemoryDatabase:
    """SQLite database for JARVIS memory storage."""
    
    def __init__(self, db_path: str = "data/jarvis_memory.db"):
        """Initialize the database connection and create tables.
        
        Args:
            db_path: Path to the SQLite database file
        """
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self._create_tables()
    
    def _create_tables(self) -> None:
        """Create all required tables if they don't exist."""
        cursor = self.conn.cursor()
        
        # Conversation history
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS conversation_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                timestamp TEXT NOT NULL
            )
        """)
        
        # User preferences
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_preferences (
                key TEXT PRIMARY KEY,
                value TEXT,
                updated_at TEXT NOT NULL
            )
        """)
        
        # Frequently used applications
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS frequently_used_apps (
                app_name TEXT PRIMARY KEY,
                usage_count INTEGER DEFAULT 0,
                last_used TEXT,
                category TEXT
            )
        """)
        
        # Project information
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS project_info (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_name TEXT NOT NULL,
                description TEXT,
                status TEXT DEFAULT "active",
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        
        # Reminders
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT,
                datetime TEXT NOT NULL,
                created_at TEXT NOT NULL,
                completed INTEGER DEFAULT 0,
                reminder_type TEXT DEFAULT "default"
            )
        """)
        
        # Long-term facts about the user ("my manager is Ravi")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fact TEXT NOT NULL,
                normalized TEXT NOT NULL UNIQUE,
                category TEXT NOT NULL DEFAULT "other",
                source TEXT NOT NULL DEFAULT "voice",
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        # To-do list ("add buy milk to my list")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS todos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                normalized TEXT NOT NULL,
                done INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                done_at TEXT
            )
        """)

        # System settings
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS system_settings (
                key TEXT PRIMARY KEY,
                value TEXT,
                updated_at TEXT NOT NULL
            )
        """)
        
        self.conn.commit()
        logger.info(f"Memory database initialized at {self.db_path}")
    
    def execute(self, query: str, params: tuple = None) -> sqlite3.Cursor:
        """Execute a SQL query.
        
        Args:
            query: SQL query string
            params: Query parameters
            
        Returns:
            Cursor object
        """
        cursor = self.conn.cursor()
        if params:
            cursor.execute(query, params)
        else:
            cursor.execute(query)
        self.conn.commit()
        return cursor
    
    def fetchone(self, query: str, params: tuple = None) -> Optional[dict]:
        """Execute query and fetch one row.
        
        Args:
            query: SQL query string
            params: Query parameters
            
        Returns:
            Dictionary row or None
        """
        cursor = self.conn.cursor()
        if params:
            cursor.execute(query, params)
        else:
            cursor.execute(query)
        row = cursor.fetchone()
        return dict(row) if row else None
    
    def fetchall(self, query: str, params: tuple = None) -> List[dict]:
        """Execute query and fetch all rows.
        
        Args:
            query: SQL query string
            params: Query parameters
            
        Returns:
            List of dictionaries
        """
        cursor = self.conn.cursor()
        if params:
            cursor.execute(query, params)
        else:
            cursor.execute(query)
        rows = cursor.fetchall()
        return [dict(row) for row in rows]
    
    # Conversation history methods
    
    def add_conversation(self, role: str, content: str) -> None:
        """Add a conversation entry.
        
        Args:
            role: "user" or "assistant"
            content: The conversation content
        """
        timestamp = dt.datetime.now().isoformat()
        self.execute(
            "INSERT INTO conversation_history (role, content, timestamp) VALUES (?, ?, ?)",
            (role, content, timestamp)
        )
    
    def get_conversation_history(self, limit: int = 50) -> List[dict]:
        """Get conversation history.
        
        Args:
            limit: Maximum number of entries to return
            
        Returns:
            List of conversation entries
        """
        return self.fetchall(
            "SELECT role, content, timestamp FROM conversation_history ORDER BY timestamp DESC LIMIT ?",
            (limit,)
        )
    
    # User preferences methods
    
    def set_preference(self, key: str, value: str) -> None:
        """Set a user preference.

        Args:
            key: Preference key
            value: Preference value (stringified)
        """
        timestamp = dt.datetime.now().isoformat()
        self.execute(
            "INSERT INTO user_preferences (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = ?, updated_at = ?",
            (key, value, timestamp, value, timestamp)
        )
    
    def get_preference(self, key: str, default: str = None) -> Optional[str]:
        """Get a user preference.
        
        Args:
            key: Preference key
            default: Default value if not found
            
        Returns:
            Preference value or default
        """
        result = self.fetchone(
            "SELECT value FROM user_preferences WHERE key = ?",
            (key,)
        )
        return result["value"] if result else default
    
    # Frequently used apps methods
    
    def record_app_usage(self, app_name: str, category: str = "general") -> None:
        """Record that an application was used.
        
        Args:
            app_name: Name of the application
            category: Category hint
        """
        # Increment usage count
        self.execute(
            """INSERT INTO frequently_used_apps (app_name, usage_count, last_used, category)
               VALUES (?, 1, ?, ?)
               ON CONFLICT(app_name) DO UPDATE SET
                   usage_count = usage_count + 1,
                   last_used = ?,
                   category = COALESCE(?, category)""",
            (
                app_name,
                dt.datetime.now().isoformat(),
                category,
                dt.datetime.now().isoformat(),
                category,
            )
        )
    
    def get_frequently_used_apps(self, limit: int = 10) -> List[dict]:
        """Get frequently used applications.
        
        Args:
            limit: Maximum number of apps to return
            
        Returns:
            List of app usage records
        """
        return self.fetchall(
            "SELECT app_name, usage_count, last_used, category "
            "FROM frequently_used_apps ORDER BY usage_count DESC LIMIT ?",
            (limit,)
        )
    
    # Reminders methods
    
    def add_reminder(self, title: str, description: str, due_at: str,
                     reminder_type: str = "default") -> int:
        """Add a reminder to the database.

        Args:
            title: Reminder title
            description: Reminder description
            due_at: ISO format datetime string
            reminder_type: Type of reminder

        Returns:
            The reminder ID
        """
        cursor = self.execute(
            """INSERT INTO reminders (title, description, datetime, created_at, reminder_type)
               VALUES (?, ?, ?, ?, ?)""",
            (title, description, due_at, dt.datetime.now().isoformat(), reminder_type)
        )
        return int(cursor.lastrowid or 0)
    
    def get_reminders(self, completed: int = None, limit: int = 50) -> List[dict]:
        """Get reminders from the database.
        
        Args:
            completed: Filter by completion status (None = all)
            limit: Maximum number of reminders
            
        Returns:
            List of reminder records
        """
        query = "SELECT * FROM reminders WHERE completed = ? ORDER BY datetime ASC LIMIT ?"
        completed_val = completed if completed is not None else 0
        return self.fetchall(query, (completed_val, limit))
    
    def mark_reminder_completed(self, reminder_id: int) -> None:
        """Mark a reminder as completed.
        
        Args:
            reminder_id: The reminder ID to mark
        """
        self.execute(
            "UPDATE reminders SET completed = 1 WHERE id = ?",
            (reminder_id,)
        )
    
    # Project information methods
    
    def add_project(self, project_name: str, description: str = "", 
                    status: str = "active") -> int:
        """Add a project entry.
        
        Args:
            project_name: Name of the project
            description: Project description
            status: Project status
            
        Returns:
            The project ID
        """
        cursor = self.execute(
            """INSERT INTO project_info (project_name, description, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?)""",
            (project_name, description, status,
             dt.datetime.now().isoformat(),
             dt.datetime.now().isoformat())
        )
        return int(cursor.lastrowid or 0)
    
    def get_projects(self) -> List[dict]:
        """Get all projects.
        
        Returns:
            List of project records
        """
        return self.fetchall(
            "SELECT * FROM project_info ORDER BY created_at DESC"
        )
    
    # User facts methods

    def add_fact(self, fact: str, normalized: str, category: str,
                 source: str = "voice") -> Optional[int]:
        """Insert a fact. Returns its id, or None if it already exists."""
        now = dt.datetime.now().isoformat()
        cursor = self.execute(
            """INSERT OR IGNORE INTO user_facts
               (fact, normalized, category, source, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (fact, normalized, category, source, now, now),
        )
        return int(cursor.lastrowid) if cursor.rowcount else None

    def get_fact_by_normalized(self, normalized: str) -> Optional[dict]:
        return self.fetchone(
            "SELECT id, fact, category, source, created_at FROM user_facts "
            "WHERE normalized = ?", (normalized,))

    def get_facts(self, limit: int = 200) -> List[dict]:
        """All facts, newest first."""
        return self.fetchall(
            "SELECT id, fact, category, source, created_at FROM user_facts "
            "ORDER BY id DESC LIMIT ?", (limit,))

    def delete_facts(self, ids: List[int]) -> int:
        """Delete facts by id. Returns the number removed."""
        if not ids:
            return 0
        marks = ",".join("?" for _ in ids)
        cursor = self.execute(
            f"DELETE FROM user_facts WHERE id IN ({marks})", tuple(ids))
        return cursor.rowcount or 0

    # To-do methods

    def add_todo(self, text: str, normalized: str) -> int:
        cursor = self.execute(
            "INSERT INTO todos (text, normalized, created_at) VALUES (?, ?, ?)",
            (text, normalized, dt.datetime.now().isoformat()))
        return int(cursor.lastrowid or 0)

    def get_todos(self, include_done: bool = False, limit: int = 200) -> List[dict]:
        """Open to-dos oldest first (done ones last when included)."""
        where = "" if include_done else "WHERE done = 0"
        return self.fetchall(
            f"SELECT id, text, normalized, done, created_at, done_at FROM todos "
            f"{where} ORDER BY done ASC, id ASC LIMIT ?", (limit,))

    def set_todos_done(self, ids: List[int], done: bool = True) -> int:
        if not ids:
            return 0
        marks = ",".join("?" for _ in ids)
        stamp = dt.datetime.now().isoformat() if done else None
        cursor = self.execute(
            f"UPDATE todos SET done = ?, done_at = ? WHERE id IN ({marks})",
            (1 if done else 0, stamp, *ids))
        return cursor.rowcount or 0

    def delete_todos(self, ids: List[int]) -> int:
        if not ids:
            return 0
        marks = ",".join("?" for _ in ids)
        cursor = self.execute(f"DELETE FROM todos WHERE id IN ({marks})", tuple(ids))
        return cursor.rowcount or 0

    def close(self) -> None:
        """Close the database connection."""
        if self.conn:
            self.conn.close()
            logger.info("Memory database connection closed")