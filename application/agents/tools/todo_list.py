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
                todo_complete, todo_delete. The legacy unprefixed names
                (list, create, get, update, complete, delete) are also accepted.
            **kwargs: Parameters for the action.

        Returns:
            A dictionary payload containing at least a ``status_code`` key.
        """
        if not self.user_id:
            return {
                "status_code": 401,
                "message": "Error: TodoListTool requires a valid user_id.",
            }

        # Actions use the same tool-prefixed naming convention as the other
        # tools (for example ``ddg_web_search`` or ``postgres_execute_sql``).
        normalized_action = (
            action_name[len("todo_") :]
            if action_name.startswith("todo_")
            else action_name
        )

        if normalized_action == "list":
            return self._list()

        if normalized_action == "create":
            return self._create(
                kwargs.get("title", ""),
                kwargs.get("description", ""),
            )

        if normalized_action == "get":
            return self._get(kwargs.get("todo_id"))

        if normalized_action == "update":
            updates = kwargs.get("updates")
            updates = dict(updates) if isinstance(updates, dict) else {}
            for field in ("title", "description", "status"):
                if field in kwargs:
                    updates.setdefault(field, kwargs[field])
            return self._update(kwargs.get("todo_id"), updates)

        if normalized_action == "complete":
            return self._complete(kwargs.get("todo_id"))

        if normalized_action == "delete":
            return self._delete(kwargs.get("todo_id"))

        return {
            "status_code": 400,
            "message": f"Unknown action: {action_name}",
        }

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
                        },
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
                            "description": "Fields to update on the todo.",
                            "properties": {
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
                                },
                            },
                        },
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

    def _serialize_todo(self, doc: Dict[str, Any]) -> Dict[str, Any]:
        """Return a JSON-friendly representation of a todo document."""
        todo = {
            "todo_id": doc.get("todo_id"),
            "title": doc.get("title", "Untitled"),
            "description": doc.get("description", ""),
            "status": doc.get("status", "open"),
        }
        for key in ("created_at", "updated_at"):
            value = doc.get(key)
            if isinstance(value, datetime):
                todo[key] = value.isoformat()
            elif value is not None:
                todo[key] = value
        return todo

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
        cursor = self.collection.find(
            {"user_id": self.user_id, "tool_id": self.tool_id}
        )
        todos = list(cursor)
        todos.sort(key=lambda doc: self._coerce_todo_id(doc.get("todo_id")) or 0)

        serialized = [self._serialize_todo(doc) for doc in todos]
        return {
            "status_code": 200,
            "todos": serialized,
            "count": len(serialized),
            "message": (
                "Todos retrieved successfully."
                if serialized
                else "No todos found."
            ),
        }

    def _create(self, title: str, description: str = "") -> Dict[str, Any]:
        """Create a new todo item."""
        title = (title or "").strip()
        if not title:
            return {
                "status_code": 400,
                "message": "Error: Title is required.",
            }

        description = (description or "").strip()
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
            "todo_id": todo_id,
            "todo": self._serialize_todo(doc),
            "message": f"Todo created with ID {todo_id}.",
        }

    def _get(self, todo_id: Optional[Any]) -> Dict[str, Any]:
        """Get a specific todo by ID."""
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return {
                "status_code": 400,
                "message": "Error: todo_id must be a positive integer.",
            }

        doc = self.collection.find_one({
            "user_id": self.user_id,
            "tool_id": self.tool_id,
            "todo_id": parsed_todo_id
        })

        if not doc:
            return {
                "status_code": 404,
                "message": f"Error: Todo with ID {parsed_todo_id} not found.",
            }

        return {
            "status_code": 200,
            "todo": self._serialize_todo(doc),
            "message": "Todo retrieved successfully.",
        }

    def _update(
        self,
        todo_id: Optional[Any],
        updates: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Update a todo's fields by ID."""
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return {
                "status_code": 400,
                "message": "Error: todo_id must be a positive integer.",
            }

        if not isinstance(updates, dict) or not updates:
            return {
                "status_code": 400,
                "message": "Error: No updates provided.",
            }

        allowed_updates: Dict[str, Any] = {}
        for field in ("title", "description", "status"):
            if field in updates:
                value = updates[field]
                if isinstance(value, str):
                    value = value.strip()
                allowed_updates[field] = value

        if not allowed_updates:
            return {
                "status_code": 400,
                "message": "Error: No supported update fields provided.",
            }

        if "title" in allowed_updates and not allowed_updates["title"]:
            return {
                "status_code": 400,
                "message": "Error: Title is required.",
            }

        allowed_updates["updated_at"] = datetime.now()
        result = self.collection.update_one(
            {
                "user_id": self.user_id,
                "tool_id": self.tool_id,
                "todo_id": parsed_todo_id,
            },
            {"$set": allowed_updates},
        )

        if result.matched_count == 0:
            return {
                "status_code": 404,
                "message": f"Error: Todo with ID {parsed_todo_id} not found.",
            }

        doc = self.collection.find_one({
            "user_id": self.user_id,
            "tool_id": self.tool_id,
            "todo_id": parsed_todo_id,
        })
        return {
            "status_code": 200,
            "todo": self._serialize_todo(doc) if doc else None,
            "message": f"Todo {parsed_todo_id} updated.",
        }

    def _complete(self, todo_id: Optional[Any]) -> Dict[str, Any]:
        """Mark a todo as completed."""
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return {
                "status_code": 400,
                "message": "Error: todo_id must be a positive integer.",
            }

        result = self.collection.update_one(
            {
                "user_id": self.user_id,
                "tool_id": self.tool_id,
                "todo_id": parsed_todo_id,
            },
            {"$set": {"status": "completed", "updated_at": datetime.now()}},
        )

        if result.matched_count == 0:
            return {
                "status_code": 404,
                "message": f"Error: Todo with ID {parsed_todo_id} not found.",
            }

        doc = self.collection.find_one({
            "user_id": self.user_id,
            "tool_id": self.tool_id,
            "todo_id": parsed_todo_id,
        })
        return {
            "status_code": 200,
            "todo": self._serialize_todo(doc) if doc else None,
            "message": f"Todo {parsed_todo_id} marked as completed.",
        }

    def _delete(self, todo_id: Optional[Any]) -> Dict[str, Any]:
        """Delete a specific todo by ID."""
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return {
                "status_code": 400,
                "message": "Error: todo_id must be a positive integer.",
            }

        result = self.collection.delete_one({
            "user_id": self.user_id,
            "tool_id": self.tool_id,
            "todo_id": parsed_todo_id
        })

        if result.deleted_count == 0:
            return {
                "status_code": 404,
                "message": f"Error: Todo with ID {parsed_todo_id} not found.",
            }

        return {
            "status_code": 200,
            "todo_id": parsed_todo_id,
            "message": f"Todo {parsed_todo_id} deleted.",
        }
