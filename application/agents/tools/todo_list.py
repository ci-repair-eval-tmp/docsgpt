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

    # Keep accepting the original, unprefixed action names so tool records that
    # were created before the actions were namespaced keep working.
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
                todo_complete, todo_delete. The historical unprefixed names
                (list, create, get, update, complete, delete) are also accepted.
            **kwargs: Parameters for the action.

        Returns:
            A dictionary describing the result. Responses always include a
            ``status_code`` and, where applicable, the affected todo or todos.
        """
        if not self.user_id:
            return {
                "status_code": 401,
                "message": "Error: TodoListTool requires a valid user_id.",
            }

        normalized_action = self._ACTION_ALIASES.get(action_name, action_name)

        if normalized_action == "todo_list":
            return self._list()

        if normalized_action == "todo_create":
            return self._create(
                kwargs.get("title", ""),
                kwargs.get("description", ""),
            )

        if normalized_action == "todo_get":
            return self._get(kwargs.get("todo_id"))

        if normalized_action == "todo_update":
            updates = kwargs.get("updates")
            if updates is None:
                # Support the older single-field update signature as well.
                title = kwargs.get("title")
                updates = {"title": title} if title is not None else {}
            return self._update(kwargs.get("todo_id"), updates)

        if normalized_action == "todo_complete":
            return self._complete(kwargs.get("todo_id"))

        if normalized_action == "todo_delete":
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
                "description": "Update fields on a todo by ID.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "todo_id": {
                            "type": "integer",
                            "description": "The ID of the todo to update."
                        },
                        "updates": {
                            "type": "object",
                            "description": "Fields to update (title, description, status).",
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

    @staticmethod
    def _todo_to_dict(doc: Dict[str, Any]) -> Dict[str, Any]:
        """Return a JSON-friendly copy of a todo document."""
        return {
            key: value
            for key, value in doc.items()
            if key not in {"_id", "user_id", "tool_id"}
        }

    def _list(self) -> Dict[str, Any]:
        """List all todos for the user."""
        cursor = self.collection.find({"user_id": self.user_id, "tool_id": self.tool_id})
        todos = [self._todo_to_dict(doc) for doc in cursor]

        return {
            "status_code": 200,
            "todos": todos,
            "count": len(todos),
        }

    def _create(self, title: str, description: str = "") -> Dict[str, Any]:
        """Create a new todo item."""
        title = (title or "").strip()
        if not title:
            return {
                "status_code": 400,
                "message": "Error: Title is required.",
            }

        now = datetime.now()
        todo_id = self._get_next_todo_id()

        doc = {
            "todo_id": todo_id,
            "user_id": self.user_id,
            "tool_id": self.tool_id,
            "title": title,
            "description": description or "",
            "status": "open",
            "created_at": now,
            "updated_at": now,
        }
        self.collection.insert_one(doc)
        return {
            "status_code": 201,
            "todo_id": todo_id,
            "todo": self._todo_to_dict(doc),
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
            "todo": self._todo_to_dict(doc),
        }

    def _update(self, todo_id: Optional[Any], updates: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Update fields on a todo by ID."""
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return {
                "status_code": 400,
                "message": "Error: todo_id must be a positive integer.",
            }

        if not isinstance(updates, dict) or not updates:
            return {
                "status_code": 400,
                "message": "Error: No update fields provided.",
            }

        allowed_fields = {"title", "description", "status"}
        update_values: Dict[str, Any] = {}
        for field, value in updates.items():
            if field not in allowed_fields:
                continue
            if field == "title":
                value = (value or "").strip()
                if not value:
                    return {
                        "status_code": 400,
                        "message": "Error: Title is required.",
                    }
            update_values[field] = value

        if not update_values:
            return {
                "status_code": 400,
                "message": "Error: No valid update fields provided.",
            }

        update_values["updated_at"] = datetime.now()
        result = self.collection.update_one(
            {"user_id": self.user_id, "tool_id": self.tool_id, "todo_id": parsed_todo_id},
            {"$set": update_values}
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
            "todo": self._todo_to_dict(doc) if doc else None,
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
            {"user_id": self.user_id, "tool_id": self.tool_id, "todo_id": parsed_todo_id},
            {"$set": {"status": "completed", "updated_at": datetime.now()}}
        )

        if result.matched_count == 0:
            return {
                "status_code": 404,
                "message": f"Error: Todo with ID {parsed_todo_id} not found.",
            }

        return {
            "status_code": 200,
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
            "message": f"Todo {parsed_todo_id} deleted.",
        }
