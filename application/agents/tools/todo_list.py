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
    def execute_action(self, action_name: str, **kwargs: Any) -> Any:
        """Execute an action by name.

        Supports both the short action names exposed in the tool metadata
        (``create``, ``get``, ...) and the ``todo_``-prefixed names used by
        callers addressing the tool's public API. Prefixed actions return a
        structured result containing a ``status_code``; short names retain the
        human-readable string response consumed by the agent.

        Args:
            action_name: One of list, create, get, update, complete, delete,
                optionally prefixed with ``todo_``.
            **kwargs: Parameters for the action.

        Returns:
            A structured result for ``todo_*`` actions, otherwise a
            human-readable string result.
        """
        structured = action_name.startswith("todo_")
        normalized_name = action_name[len("todo_"):] if structured else action_name

        if not self.user_id:
            result = self._error(400, "Error: TodoListTool requires a valid user_id.")
        elif normalized_name == "list":
            result = self._list()
        elif normalized_name == "create":
            result = self._create(
                kwargs.get("title", ""),
                kwargs.get("description", ""),
            )
        elif normalized_name == "get":
            result = self._get(kwargs.get("todo_id"))
        elif normalized_name == "update":
            result = self._update(kwargs.get("todo_id"), kwargs.get("updates"), kwargs)
        elif normalized_name == "complete":
            result = self._complete(kwargs.get("todo_id"))
        elif normalized_name == "delete":
            result = self._delete(kwargs.get("todo_id"))
        else:
            result = self._error(400, f"Unknown action: {action_name}")

        return result if structured else result["message"]

    def get_actions_metadata(self) -> List[Dict[str, Any]]:
        """Return JSON metadata describing supported actions for tool schemas."""
        return [
            {
                "name": "list",
                "description": "List all todos for the user.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "create",
                "description": "Create a new todo item.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "title": {
                            "type": "string",
                            "description": "Title of the todo item."
                        }
                    },
                    "required": ["title"],
                },
            },
            {
                "name": "get",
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
                "name": "update",
                "description": "Update a todo's title by ID.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "todo_id": {
                            "type": "integer",
                            "description": "The ID of the todo to update."
                        },
                        "title": {
                            "type": "string",
                            "description": "The new title for the todo."
                        }
                    },
                    "required": ["todo_id", "title"],
                },
            },
            {
                "name": "complete",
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
                "name": "delete",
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
    def _error(status_code: int, message: str) -> Dict[str, Any]:
        """Build an error response."""
        return {"status_code": status_code, "message": message}

    @staticmethod
    def _serialize_timestamp(value: Any) -> Any:
        """Convert stored timestamps into JSON-friendly values."""
        if isinstance(value, datetime):
            return value.isoformat()
        return value

    def _serialize_todo(self, doc: Dict[str, Any]) -> Dict[str, Any]:
        """Return the public representation of a todo document."""
        return {
            "todo_id": self._coerce_todo_id(doc.get("todo_id")),
            "title": doc.get("title", ""),
            "description": doc.get("description", ""),
            "status": doc.get("status", "open"),
            "created_at": self._serialize_timestamp(doc.get("created_at")),
            "updated_at": self._serialize_timestamp(doc.get("updated_at")),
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
        todos = [self._serialize_todo(doc) for doc in cursor]
        todos.sort(key=lambda todo: todo["todo_id"] or 0)

        if not todos:
            return {"status_code": 200, "message": "No todos found.", "todos": []}

        result_lines = ["Todos:"]
        for todo in todos:
            result_lines.append(f"[{todo['todo_id']}] {todo['title']} ({todo['status']})")

        return {
            "status_code": 200,
            "message": "\n".join(result_lines),
            "todos": todos,
        }

    def _create(self, title: str, description: str = "") -> Dict[str, Any]:
        """Create a new todo item."""
        title = (title or "").strip()
        if not title:
            return self._error(400, "Error: Title is required.")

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

        todo = self._serialize_todo(doc)
        message = f"Todo [{parsed_todo_id}]:\nTitle: {todo['title']}\nStatus: {todo['status']}"
        if todo["description"]:
            message += f"\nDescription: {todo['description']}"

        return {"status_code": 200, "message": message, "todo": todo}

    def _update(
        self,
        todo_id: Optional[Any],
        updates: Optional[Dict[str, Any]],
        kwargs: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Update a todo by ID."""
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return self._error(400, "Error: todo_id must be a positive integer.")

        if updates is None:
            updates = {
                key: kwargs[key]
                for key in ("title", "description", "status")
                if key in kwargs
            }
        elif not isinstance(updates, dict):
            return self._error(400, "Error: updates must be an object.")

        if not updates:
            return self._error(400, "Error: No updates provided.")

        allowed_updates: Dict[str, Any] = {}
        if "title" in updates:
            title = (updates["title"] or "").strip()
            if not title:
                return self._error(400, "Error: Title is required.")
            allowed_updates["title"] = title
        if "description" in updates:
            allowed_updates["description"] = (updates["description"] or "").strip()
        if "status" in updates:
            allowed_updates["status"] = (updates["status"] or "").strip()

        if not allowed_updates:
            return self._error(400, "Error: No supported fields to update.")

        allowed_updates["updated_at"] = datetime.now()
        result = self.collection.update_one(
            {"user_id": self.user_id, "tool_id": self.tool_id, "todo_id": parsed_todo_id},
            {"$set": allowed_updates}
        )

        if result.matched_count == 0:
            return self._error(404, f"Error: Todo with ID {parsed_todo_id} not found.")

        doc = self.collection.find_one({
            "user_id": self.user_id,
            "tool_id": self.tool_id,
            "todo_id": parsed_todo_id
        })
        message = (
            f"Todo {parsed_todo_id} updated to: {allowed_updates['title']}"
            if "title" in allowed_updates
            else f"Todo {parsed_todo_id} updated."
        )
        return {
            "status_code": 200,
            "message": message,
            "todo": self._serialize_todo(doc) if doc else None,
        }

    def _complete(self, todo_id: Optional[Any]) -> Dict[str, Any]:
        """Mark a todo as completed."""
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return self._error(400, "Error: todo_id must be a positive integer.")

        result = self.collection.update_one(
            {"user_id": self.user_id, "tool_id": self.tool_id, "todo_id": parsed_todo_id},
            {"$set": {"status": "completed", "updated_at": datetime.now()}}
        )

        if result.matched_count == 0:
            return self._error(404, f"Error: Todo with ID {parsed_todo_id} not found.")

        doc = self.collection.find_one({
            "user_id": self.user_id,
            "tool_id": self.tool_id,
            "todo_id": parsed_todo_id
        })
        return {
            "status_code": 200,
            "message": f"Todo {parsed_todo_id} marked as completed.",
            "todo": self._serialize_todo(doc) if doc else None,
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

        if result.deleted_count == 0:
            return self._error(404, f"Error: Todo with ID {parsed_todo_id} not found.")

        return {
            "status_code": 200,
            "message": f"Todo {parsed_todo_id} deleted.",
            "todo_id": parsed_todo_id,
        }
