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

    # Fields that callers are allowed to update on a todo.
    _UPDATABLE_FIELDS = ("title", "description", "status")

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

        Action names may either be the bare action ("create") or prefixed with
        the tool name ("todo_create").  The latter is what is advertised in the
        action metadata and what agents are expected to call.

        Args:
            action_name: One of list, create, get, update, complete, delete.
            **kwargs: Parameters for the action.

        Returns:
            A dictionary containing an HTTP-like ``status_code`` and the result
            of the action.
        """
        if not self.user_id:
            return self._error(401, "Error: TodoListTool requires a valid user_id.")

        action = self._normalize_action_name(action_name)

        if action == "list":
            return self._list()

        if action == "create":
            return self._create(
                kwargs.get("title", ""),
                kwargs.get("description", ""),
            )

        if action == "get":
            return self._get(kwargs.get("todo_id"))

        if action == "update":
            # ``updates`` is the documented shape.  Accepting title/description/
            # status directly keeps the tool usable by older callers too.
            direct_updates = {
                field: kwargs[field]
                for field in self._UPDATABLE_FIELDS
                if field in kwargs
            }
            return self._update(
                kwargs.get("todo_id"),
                updates=kwargs.get("updates"),
                direct_updates=direct_updates,
            )

        if action == "complete":
            return self._complete(kwargs.get("todo_id"))

        if action == "delete":
            return self._delete(kwargs.get("todo_id"))

        return self._error(400, f"Unknown action: {action_name}")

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
                            "description": "Optional detailed description of the todo item."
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
                "description": "Update a todo's title, description, or status by ID.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "todo_id": {
                            "type": "integer",
                            "description": "The ID of the todo to update."
                        },
                        "updates": {
                            "type": "object",
                            "description": "Fields to update (title, description, status)."
                        },
                        "title": {
                            "type": "string",
                            "description": "The new title for the todo."
                        },
                        "description": {
                            "type": "string",
                            "description": "The new description for the todo."
                        },
                        "status": {
                            "type": "string",
                            "description": "The new status for the todo."
                        }
                    },
                    "required": ["todo_id"],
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
    def _normalize_action_name(self, action_name: str) -> str:
        """Accept both bare and tool-prefixed action names."""
        action = (action_name or "").strip()
        if action.startswith("todo_list."):
            action = action[len("todo_list."):]
        if action.startswith("todo_"):
            action = action[len("todo_"):]
        return action

    def _error(self, status_code: int, message: str) -> Dict[str, Any]:
        return {"status_code": status_code, "message": message, "error": message}

    def _serialize_todo(self, doc: Dict[str, Any]) -> Dict[str, Any]:
        """Return a JSON-friendly representation of a stored todo."""
        return {
            "todo_id": doc.get("todo_id"),
            "title": doc.get("title", ""),
            "description": doc.get("description", ""),
            "status": doc.get("status", "open"),
            "created_at": doc.get("created_at"),
            "updated_at": doc.get("updated_at"),
        }

    def _coerce_todo_id(self, value: Optional[Any]) -> Optional[int]:
        """Convert todo identifiers to sequential integers."""
        if value is None:
            return None

        if isinstance(value, bool):
            return None

        if isinstance(value, int):
            return value if value > 0 else None

        if isinstance(value, str):
            stripped = value.strip()
            if stripped.isdigit():
                numeric_value = int(stripped)
                return numeric_value if numeric_value > 0 else None

        return None

    def _get_next_todo_id(self) -> int:
        """Get the next sequential todo_id for this user and tool.

        Returns a simple integer (1, 2, 3, ...) scoped to this user/tool.
        With 5-10 todos max, scanning is negligible.
        """
        # Find all todos for this user/tool and get their IDs.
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
        todos = [self._serialize_todo(doc) for doc in cursor]

        return {
            "status_code": 200,
            "message": f"Found {len(todos)} todo(s).",
            "todos": todos,
        }

    def _create(self, title: str, description: str = "") -> Dict[str, Any]:
        """Create a new todo item."""
        title = (title or "").strip()
        if not title:
            return self._error(400, "Error: Title is required.")

        if description is None:
            description = ""
        elif not isinstance(description, str):
            description = str(description)

        now = datetime.now()
        todo_id = self._get_next_todo_id()

        doc = {
            "todo_id": todo_id,
            "user_id": self.user_id,
            "tool_id": self.tool_id,
            "title": title,
            "description": description,
            "status": "open",
            "created_at": now,
            "updated_at": now,
        }
        self.collection.insert_one(doc)
        return {
            "status_code": 201,
            "message": f"Todo created with ID {todo_id}: {title}",
            "todo_id": todo_id,
            "todo": self._serialize_todo(doc),
        }

    def _get(self, todo_id: Optional[Any]) -> Dict[str, Any]:
        """Get a specific todo by ID."""
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return self._error(400, "Error: todo_id must be a positive integer.")

        doc = self.collection.find_one({
            "user_id": self.user_id,
            "tool_id": self.tool_id,
            "todo_id": parsed_todo_id
        })

        if not doc:
            return self._error(404, f"Error: Todo with ID {parsed_todo_id} not found.")

        return {
            "status_code": 200,
            "message": f"Todo with ID {parsed_todo_id} retrieved.",
            "todo": self._serialize_todo(doc),
        }

    def _update(
        self,
        todo_id: Optional[Any],
        updates: Optional[Dict[str, Any]] = None,
        direct_updates: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Update fields on a todo by ID."""
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return self._error(400, "Error: todo_id must be a positive integer.")

        if updates is None:
            updates = {}
        if not isinstance(updates, dict):
            return self._error(400, "Error: updates must be an object.")

        requested_updates: Dict[str, Any] = {}
        for field in self._UPDATABLE_FIELDS:
            if field in updates:
                requested_updates[field] = updates[field]
        for field, value in (direct_updates or {}).items():
            if field in self._UPDATABLE_FIELDS:
                requested_updates[field] = value

        if not requested_updates:
            return self._error(
                400,
                "Error: no updatable fields supplied (title, description, status).",
            )

        if "title" in requested_updates:
            title = (requested_updates["title"] or "").strip()
            if not title:
                return self._error(400, "Error: Title is required.")
            requested_updates["title"] = title

        requested_updates["updated_at"] = datetime.now()

        result = self.collection.update_one(
            {"user_id": self.user_id, "tool_id": self.tool_id, "todo_id": parsed_todo_id},
            {"$set": requested_updates}
        )

        if getattr(result, "matched_count", 0) == 0:
            return self._error(404, f"Error: Todo with ID {parsed_todo_id} not found.")

        response: Dict[str, Any] = {
            "status_code": 200,
            "message": f"Todo {parsed_todo_id} updated.",
            "todo_id": parsed_todo_id,
        }
        doc = self.collection.find_one({
            "user_id": self.user_id,
            "tool_id": self.tool_id,
            "todo_id": parsed_todo_id,
        })
        if doc:
            response["todo"] = self._serialize_todo(doc)
        return response

    def _complete(self, todo_id: Optional[Any]) -> Dict[str, Any]:
        """Mark a todo as completed."""
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return self._error(400, "Error: todo_id must be a positive integer.")

        result = self.collection.update_one(
            {"user_id": self.user_id, "tool_id": self.tool_id, "todo_id": parsed_todo_id},
            {"$set": {"status": "completed", "updated_at": datetime.now()}}
        )

        if getattr(result, "matched_count", 0) == 0:
            return self._error(404, f"Error: Todo with ID {parsed_todo_id} not found.")

        return {
            "status_code": 200,
            "message": f"Todo {parsed_todo_id} marked as completed.",
            "todo_id": parsed_todo_id,
        }

    def _delete(self, todo_id: Optional[Any]) -> Dict[str, Any]:
        """Delete a specific todo by ID."""
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return self._error(400, "Error: todo_id must be a positive integer.")

        result = self.collection.delete_one({
            "user_id": self.user_id,
            "tool_id": self.tool_id,
            "todo_id": parsed_todo_id
        })

        if getattr(result, "deleted_count", 0) == 0:
            return self._error(404, f"Error: Todo with ID {parsed_todo_id} not found.")

        return {
            "status_code": 200,
            "message": f"Todo {parsed_todo_id} deleted.",
            "todo_id": parsed_todo_id,
        }
