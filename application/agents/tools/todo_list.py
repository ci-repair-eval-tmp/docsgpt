from datetime import datetime
from typing import Any, Dict, List, Optional
import uuid

from .base import Tool
from application.core.mongo_db import MongoDB
from application.core.settings import settings


class TodoListTool(Tool):
    """Todo List

    Manages todo items for users. Supports creating, viewing, updating, and deleting todos.
    """

    def __init__(self, tool_config: Optional[Dict[str, Any]] = None, user_id: Optional[str] = None) -> None:
        """Initialize the tool.

        Args:
            tool_config: Optional tool configuration. Should include:
                - tool_id: Unique identifier for this todo list tool instance (from user_tools._id)
                           This ensures each user's tool configuration has isolated todos
            user_id: The authenticated user's id (should come from decoded_token["sub"]).
        """
        self.user_id: Optional[str] = user_id

        # Get tool_id from configuration (passed from user_tools._id in production)
        # In production, tool_id is the MongoDB ObjectId string from user_tools collection
        if tool_config and "tool_id" in tool_config:
            self.tool_id = tool_config["tool_id"]
        elif user_id:
            # Fallback for backward compatibility or testing
            self.tool_id = f"default_{user_id}"
        else:
            # Last resort fallback (shouldn't happen in normal use)
            self.tool_id = str(uuid.uuid4())

        db = MongoDB.get_client()[settings.MONGO_DB_NAME]
        self.collection = db["todos"]

    # -----------------------------
    # Action implementations
    # -----------------------------
    def execute_action(self, action_name: str, **kwargs: Any) -> Dict[str, Any]:
        """Execute an action by name.

        Args:
            action_name: One of todo_list, todo_create, todo_get, todo_update,
                todo_complete, todo_delete. The legacy unprefixed names are also accepted.
            **kwargs: Parameters for the action.

        Returns:
            A structured result dictionary containing a status_code.
        """
        if not self.user_id:
            return {"status_code": 401, "error": "TodoListTool requires a valid user_id."}

        normalized = action_name[5:] if action_name.startswith("todo_") else action_name

        if normalized == "list":
            return self._list()

        if normalized == "create":
            return self._create(
                kwargs.get("title", ""),
                kwargs.get("description", "")
            )

        if normalized == "get":
            return self._get(kwargs.get("todo_id"))

        if normalized == "update":
            updates = kwargs.get("updates")
            if not isinstance(updates, dict):
                updates = {}
            if "title" in kwargs and "title" not in updates:
                updates = {**updates, "title": kwargs.get("title")}
            return self._update(kwargs.get("todo_id"), updates)

        if normalized == "complete":
            return self._complete(kwargs.get("todo_id"))

        if normalized == "delete":
            return self._delete(kwargs.get("todo_id"))

        return {"status_code": 400, "error": f"Unknown action: {action_name}"}

    def get_actions_metadata(self) -> List[Dict[str, Any]]:
        """Return JSON metadata describing supported actions for tool schemas."""
        return [
            {
                "name": "todo_list",
                "description": "List all todos for the user.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "todo_create",
                "description": "Create a new todo item.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "title": {
                            "type": "string",
                            "description": "Title of the todo item."
                        },
                        "description": {
                            "type": "string",
                            "description": "Optional description of the todo item."
                        }
                    },
                    "required": ["title"],
                },
            },
            {
                "name": "todo_get",
                "description": "Get a specific todo by ID.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "todo_id": {
                            "type": "integer",
                            "description": "The ID of the todo to retrieve."
                        }
                    },
                    "required": ["todo_id"],
                },
            },
            {
                "name": "todo_update",
                "description": "Update a todo's fields by ID.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "todo_id": {
                            "type": "integer",
                            "description": "The ID of the todo to update."
                        },
                        "updates": {
                            "type": "object",
                            "description": "Fields to update, e.g. title, description or status."
                        }
                    },
                    "required": ["todo_id", "updates"],
                },
            },
            {
                "name": "todo_complete",
                "description": "Mark a todo as completed.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "todo_id": {
                            "type": "integer",
                            "description": "The ID of the todo to mark as completed."
                        }
                    },
                    "required": ["todo_id"],
                },
            },
            {
                "name": "todo_delete",
                "description": "Delete a specific todo by ID.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "todo_id": {
                            "type": "integer",
                            "description": "The ID of the todo to delete."
                        }
                    },
                    "required": ["todo_id"],
                },
            },
        ]

    def get_config_requirements(self) -> Dict[str, Any]:
        """Return configuration requirements."""
        return {}

    # -----------------------------
    # Internal helpers
    # -----------------------------
    def _coerce_todo_id(self, value: Optional[Any]) -> Optional[int]:
        """Convert todo identifiers to sequential integers."""
        if value is None:
            return None

        if isinstance(value, int):
            return value if value > 0 else None

        if isinstance(value, str):
            stripped = value.strip()
            if stripped.isdigit():
                numeric_value = int(stripped)
                return numeric_value if numeric_value > 0 else None

        return None

    @staticmethod
    def _serialize(doc: Dict[str, Any]) -> Dict[str, Any]:
        """Convert a stored todo document into a JSON-friendly dictionary."""
        def _format(value: Any) -> Any:
            return value.isoformat() if isinstance(value, datetime) else value

        return {
            "todo_id": doc.get("todo_id"),
            "title": doc.get("title", "Untitled"),
            "description": doc.get("description", ""),
            "status": doc.get("status", "open"),
            "created_at": _format(doc.get("created_at")),
            "updated_at": _format(doc.get("updated_at")),
        }

    def _get_next_todo_id(self) -> int:
        """Get the next sequential todo_id for this user and tool.

        Returns a simple integer (1, 2, 3, ...) scoped to this user/tool.
        With 5-10 todos max, scanning is negligible.
        """
        # Find all todos for this user/tool and get their IDs
        todos = list(self.collection.find(
            {"user_id": self.user_id, "tool_id": self.tool_id}
        ))

        # Find the maximum todo_id
        max_id = 0
        for todo in todos:
            todo_id = self._coerce_todo_id(todo.get("todo_id"))
            if todo_id is not None:
                max_id = max(max_id, todo_id)

        return max_id + 1

    def _list(self) -> Dict[str, Any]:
        """List all todos for the user."""
        cursor = self.collection.find({"user_id": self.user_id, "tool_id": self.tool_id})
        todos = [self._serialize(doc) for doc in cursor]
        return {"status_code": 200, "todos": todos, "count": len(todos)}

    def _create(self, title: str, description: str = "") -> Dict[str, Any]:
        """Create a new todo item."""
        title = (title or "").strip()
        if not title:
            return {"status_code": 400, "error": "Title is required."}

        now = datetime.now()
        todo_id = self._get_next_todo_id()

        doc = {
            "todo_id": todo_id,
            "user_id": self.user_id,
            "tool_id": self.tool_id,
            "title": title,
            "description": (description or "").strip(),
            "status": "open",
            "created_at": now,
            "updated_at": now,
        }
        self.collection.insert_one(doc)
        return {
            "status_code": 201,
            "todo_id": todo_id,
            "todo": self._serialize(doc),
            "message": f"Todo created with ID {todo_id}: {title}",
        }

    def _get(self, todo_id: Optional[Any]) -> Dict[str, Any]:
        """Get a specific todo by ID."""
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return {"status_code": 400, "error": "todo_id must be a positive integer."}

        doc = self.collection.find_one({
            "user_id": self.user_id,
            "tool_id": self.tool_id,
            "todo_id": parsed_todo_id
        })

        if not doc:
            return {
                "status_code": 404,
                "error": f"Todo with ID {parsed_todo_id} not found.",
            }

        return {"status_code": 200, "todo": self._serialize(doc)}

    def _update(self, todo_id: Optional[Any], updates: Dict[str, Any]) -> Dict[str, Any]:
        """Update a todo's fields by ID."""
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return {"status_code": 400, "error": "todo_id must be a positive integer."}

        if not isinstance(updates, dict) or not updates:
            return {"status_code": 400, "error": "No updates provided."}

        set_fields: Dict[str, Any] = {}

        if "title" in updates:
            title = (updates.get("title") or "").strip()
            if not title:
                return {"status_code": 400, "error": "Title is required."}
            set_fields["title"] = title

        if "description" in updates:
            set_fields["description"] = (updates.get("description") or "").strip()

        if "status" in updates:
            set_fields["status"] = updates.get("status")

        if not set_fields:
            return {"status_code": 400, "error": "No supported fields to update."}

        set_fields["updated_at"] = datetime.now()

        query = {
            "user_id": self.user_id,
            "tool_id": self.tool_id,
            "todo_id": parsed_todo_id,
        }

        result = self.collection.update_one(query, {"$set": set_fields})

        if result.matched_count == 0:
            return {
                "status_code": 404,
                "error": f"Todo with ID {parsed_todo_id} not found.",
            }

        doc = self.collection.find_one(query)
        return {
            "status_code": 200,
            "todo_id": parsed_todo_id,
            "todo": self._serialize(doc) if doc else None,
            "message": f"Todo {parsed_todo_id} updated.",
        }

    def _complete(self, todo_id: Optional[Any]) -> Dict[str, Any]:
        """Mark a todo as completed."""
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return {"status_code": 400, "error": "todo_id must be a positive integer."}

        query = {
            "user_id": self.user_id,
            "tool_id": self.tool_id,
            "todo_id": parsed_todo_id,
        }

        result = self.collection.update_one(
            query,
            {"$set": {"status": "completed", "updated_at": datetime.now()}}
        )

        if result.matched_count == 0:
            return {
                "status_code": 404,
                "error": f"Todo with ID {parsed_todo_id} not found.",
            }

        doc = self.collection.find_one(query)
        return {
            "status_code": 200,
            "todo_id": parsed_todo_id,
            "todo": self._serialize(doc) if doc else None,
            "message": f"Todo {parsed_todo_id} marked as completed.",
        }

    def _delete(self, todo_id: Optional[Any]) -> Dict[str, Any]:
        """Delete a specific todo by ID."""
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return {"status_code": 400, "error": "todo_id must be a positive integer."}

        result = self.collection.delete_one({
            "user_id": self.user_id,
            "tool_id": self.tool_id,
            "todo_id": parsed_todo_id
        })

        if result.deleted_count == 0:
            return {
                "status_code": 404,
                "error": f"Todo with ID {parsed_todo_id} not found.",
            }

        return {
            "status_code": 200,
            "todo_id": parsed_todo_id,
            "message": f"Todo {parsed_todo_id} deleted.",
        }
