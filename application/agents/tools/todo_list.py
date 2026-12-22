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

    _ACTION_ALIASES = {
        "list": "todo_list",
        "create": "todo_create",
        "get": "todo_get",
        "update": "todo_update",
        "complete": "todo_complete",
        "delete": "todo_delete",
    }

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
                todo_complete, todo_delete.
            **kwargs: Parameters for the action.

        Returns:
            A dictionary describing the result of the action.
        """
        if not self.user_id:
            return {
                "status_code": 401,
                "message": "Error: TodoListTool requires a valid user_id.",
            }

        action_name = self._ACTION_ALIASES.get(action_name, action_name)

        if action_name == "todo_list":
            return self._list()

        if action_name == "todo_create":
            return self._create(
                kwargs.get("title", ""),
                kwargs.get("description", ""),
            )

        if action_name == "todo_get":
            return self._get(kwargs.get("todo_id"))

        if action_name == "todo_update":
            return self._update(
                kwargs.get("todo_id"),
                kwargs.get("updates"),
                title=kwargs.get("title"),
                status=kwargs.get("status"),
            )

        if action_name == "todo_complete":
            return self._complete(kwargs.get("todo_id"))

        if action_name == "todo_delete":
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
                "description": "Update a todo by ID.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "todo_id": {
                            "type": "integer",
                            "description": "The ID of the todo to update."
                        },
                        "updates": {
                            "type": "object",
                            "description": "Fields to update, such as title, description, or status.",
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

    def _serialize_doc(self, doc: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Return a JSON-friendly copy of a todo document."""
        if not doc:
            return None

        serialized: Dict[str, Any] = {}
        for key, value in doc.items():
            if key == "_id":
                serialized[key] = str(value)
            elif isinstance(value, datetime):
                serialized[key] = value.isoformat()
            else:
                serialized[key] = value
        return serialized

    def _list(self) -> Dict[str, Any]:
        """List all todos for the user."""
        cursor = self.collection.find(
            {"user_id": self.user_id, "tool_id": self.tool_id}
        )
        # Show the most recently created todos first when the backend supports it.
        if hasattr(cursor, "sort"):
            cursor = cursor.sort("created_at", -1)
        todos = list(cursor)

        return {
            "status_code": 200,
            "todos": [self._serialize_doc(doc) for doc in todos],
            "message": "Todos retrieved successfully." if todos else "No todos found.",
        }

    def _create(self, title: str, description: str = "") -> Dict[str, Any]:
        """Create a new todo item."""
        title = (title or "").strip()
        if not title:
            return {"status_code": 400, "message": "Error: Title is required."}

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
            "todo": self._serialize_doc(doc),
            "message": f"Todo created with ID {todo_id}: {title}",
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
            "todo": self._serialize_doc(doc),
            "message": f"Todo {parsed_todo_id} retrieved successfully.",
        }

    def _update(
        self,
        todo_id: Optional[Any],
        updates: Optional[Dict[str, Any]] = None,
        title: Optional[str] = None,
        status: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Update fields on a todo by ID."""
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return {
                "status_code": 400,
                "message": "Error: todo_id must be a positive integer.",
            }

        if updates is None:
            updates = {}
        elif not isinstance(updates, dict):
            return {"status_code": 400, "message": "Error: updates must be an object."}
        else:
            updates = dict(updates)

        # Support the older, title-only calling convention as well.
        if title is not None:
            updates.setdefault("title", title)
        if status is not None:
            updates.setdefault("status", status)

        protected_fields = {"_id", "user_id", "tool_id", "todo_id", "created_at"}
        updates = {
            key: value for key, value in updates.items()
            if key not in protected_fields
        }

        if "title" in updates:
            updates["title"] = (updates["title"] or "").strip()
            if not updates["title"]:
                return {"status_code": 400, "message": "Error: Title is required."}

        if not updates:
            return {
                "status_code": 400,
                "message": "Error: No valid fields provided for update.",
            }

        updates["updated_at"] = datetime.now()
        result = self.collection.update_one(
            {"user_id": self.user_id, "tool_id": self.tool_id, "todo_id": parsed_todo_id},
            {"$set": updates}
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
            "todo": self._serialize_doc(doc),
            "message": f"Todo {parsed_todo_id} updated successfully.",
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
            {"user_id": self.user_id, "tool_id": self.tool_id, "todo_id": parsed_todo_id},
            {"$set": {"status": "completed", "updated_at": datetime.now()}}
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
            "todo": self._serialize_doc(doc),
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
            "message": f"Todo {parsed_todo_id} deleted successfully.",
        }
