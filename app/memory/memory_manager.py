"""JARVIS Memory Manager.

High-level interface for interacting with the SQLite memory database.
Provides convenient methods for storing, retrieving, and editing memories.
"""

import logging
import datetime as dt
from typing import Dict, Any, List, Optional
from pathlib import Path

from app.memory.database import MemoryDatabase


class MemoryManager:
    """High-level memory management for JARVIS.
    
    Provides a clean interface to the underlying SQLite database
    for storing user preferences, reminders, conversation history, etc.
    """
    
    def __init__(self, db_path: str = "data/jarvis_memory.db"):
        """Initialize the memory manager.
        
        Args:
            db_path: Path to the SQLite database file
        """
        self.db = MemoryDatabase(db_path)
        self._initialized = False
    
    def initialize(self) -> None:
        """Initialize the memory manager (called once on startup)."""
        if not self._initialized:
            # Set default preferences if not already set
            if not self.db.get_preference("first_run"):
                self.db.set_preference("first_run", "true")
                self.db.set_preference("installed_at", dt.datetime.now().isoformat())
            self._initialized = True
    
    # Preference methods
    
    def set_user_preference(self, key: str, value: Any) -> None:
        """Set a user preference value (auto-serializes to string).
        
        Args:
            key: Preference key
            value: Value to store (any type, will be stringified)
        """
        import json
        str_value = json.dumps(value) if not isinstance(value, str) else value
        self.db.set_preference(key, str_value)
    
    def get_user_preference(self, key: str, default: Any = None) -> Any:
        """Get a user preference value (auto-deserializes from JSON).
        
        Args:
            key: Preference key
            default: Default value if not found
            
        Returns:
            Deserialized value or default
        """
        import json
        str_value = self.db.get_preference(key)
        if str_value is None:
            return default
        try:
            return json.loads(str_value)
        except (json.JSONDecodeError, TypeError):
            return str_value if default is None else default
    
    # Conversation management

    def record_user_input(self, text: str) -> None:
        """Record user input in conversation history.

        Args:
            text: The user's input text
        """
        self.db.add_conversation("user", text)

    def record_assistant_response(self, text: str) -> None:
        """Record assistant response in conversation history.

        Args:
            text: The assistant's response
        """
        self.db.add_conversation("assistant", text)

    def get_recent_conversation(self, limit: int = 10) -> List[dict]:
        """Get recent conversation history.

        Args:
            limit: Maximum number of exchanges

        Returns:
            List of conversation entries
        """
        return self.db.get_conversation_history(limit)

    def clear_conversation(self) -> int:
        """Delete all conversation history.

        Returns:
            Number of rows removed.
        """
        cursor = self.db.execute("DELETE FROM conversation_history")
        return cursor.rowcount or 0

    # Preference management (view / edit / delete)

    def list_preferences(self) -> Dict[str, str]:
        """Return all stored user preferences as a dict."""
        rows = self.db.fetchall(
            "SELECT key, value, updated_at FROM user_preferences ORDER BY key"
        )
        return {r["key"]: r["value"] for r in rows}

    def delete_user_preference(self, key: str) -> bool:
        """Delete a single preference.

        Returns:
            True if a row was removed.
        """
        cursor = self.db.execute("DELETE FROM user_preferences WHERE key = ?", (key,))
        return (cursor.rowcount or 0) > 0

    def delete_reminder(self, reminder_id: int) -> bool:
        """Delete a reminder by id.

        Returns:
            True if a row was removed.
        """
        cursor = self.db.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
        return (cursor.rowcount or 0) > 0

    def list_all_reminders(self, limit: int = 50) -> List[dict]:
        """Return reminders regardless of completion status."""
        return self.db.fetchall(
            "SELECT * FROM reminders ORDER BY datetime ASC LIMIT ?", (limit,)
        )
    
    # Reminder methods
    
    def add_reminder(self, title: str, description: str = "",
                     due_at: Optional[str] = None,
                     reminder_type: str = "default") -> int:
        """Add a reminder.

        Args:
            title: Reminder title
            description: Reminder description
            due_at: ISO format datetime string (e.g. "2024-01-15T10:00:00").
                If omitted, the current time is used as a placeholder; callers
                that need a real due time should ask the user first.
            reminder_type: Type of reminder

        Returns:
            Reminder ID
        """
        if not due_at:
            due_at = dt.datetime.now().isoformat()

        return self.db.add_reminder(title, description, due_at, reminder_type)
    
    def get_upcoming_reminders(self, limit: int = 10) -> List[dict]:
        """Get upcoming (uncompleted) reminders.
        
        Args:
            limit: Maximum number of reminders
            
        Returns:
            List of reminder dictionaries
        """
        return self.db.get_reminders(completed=0, limit=limit)
    
    # App usage tracking
    
    def track_app_usage(self, app_name: str, category: str = "general") -> None:
        """Track that an application was used.
        
        Args:
            app_name: Name of the application
            category: Category hint
        """
        self.db.record_app_usage(app_name, category)
    
    def get_tracked_apps(self, limit: int = 10) -> List[dict]:
        """Get tracked frequently used applications.
        
        Args:
            limit: Maximum number of apps
            
        Returns:
            List of app usage records
        """
        return self.db.get_frequently_used_apps(limit)
    
    # Project methods
    
    def add_project_info(self, project_name: str, description: str = "", 
                         status: str = "active") -> int:
        """Store project information.
        
        Args:
            project_name: Name of the project
            description: Project description
            status: Project status
            
        Returns:
            Project ID
        """
        return self.db.add_project(project_name, description, status)
    
    def get_all_projects(self) -> List[dict]:
        """Get all stored projects.
        
        Returns:
            List of project dictionaries
        """
        return self.db.get_projects()
    
    def close(self) -> None:
        """Close the database connection."""
        self.db.close()