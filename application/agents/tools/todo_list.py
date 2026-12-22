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

    # Public action names are prefixed so that they cannot collide with actions
    # exposed by other tools.  The unprefixed names are kept as backwards
    # compatible aliases for callers that used the original interface.
    _ACTION_ALIASES = {
        "list": "todo_list",
        "create": "todo_create",
        "get": "todo_get",
        "update": "todo_update",
        "complete": "todo_complete",
        "delete": "todo_delete",
    }

    # Fields that may be changed through todo_update.
    _UPDATABLE_FIELDS = {"title", "description", "status"}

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

        Args:
            action_name: One of todo_list, todo_create, todo_get, todo_update,
                todo_complete, todo_delete.  The unprefixed legacy names
                (list, create, get, update, complete, delete) are also accepted
                and retain their original human-readable string results.
            **kwargs: Parameters for the action.

        Returns:
            A dict containing a ``status_code`` (and the relevant result fields)
            for the ``todo_*`` actions, or a human-readable string for the
            legacy unprefixed actions.
        """
        # todo_* actions use the structured (dict/status-code) interface;
        # any other name is treated as a legacy, string-returning action.
        is_legacy_action = not action_name.startswith("todo_")
        normalized_action = self._ACTION_ALIASES.get(action_name, action_name)

        if not self.user_id:
            error = "Error: TodoListTool requires a valid user_id."
            if is_legacy_action:
                return error
            return {"status_code": 401, "error": error}

        if normalized_action == "todo_list":
            result = self._list()
        elif normalized_action == "todo_create":
            result = self._create(
                kwargs.get("title", ""),
                kwargs.get("description", ""),
            )
        elif normalized_action == "todo_get":
            result = self._get(kwargs.get("todo_id"))
        elif normalized_action == "todo_update":
            result = self._update(
                kwargs.get("todo_id"),
                kwargs.get("updates"),
                title=kwargs.get("title"),
                description=kwargs.get("description"),
                status=kwargs.get("status"),
            )
        elif normalized_action == "todo_complete":
            result = self._complete(kwargs.get("todo_id"))
        elif normalized_action == "todo_delete":
            result = self._delete(kwargs.get("todo_id"))
        else:
            error = f"Unknown action: {action_name}"
            if is_legacy_action:
                return error
            return {"status_code": 400, "error": error}

        if is_legacy_action:
            return self._to_legacy_string(normalized_action, result)
        return result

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
                            "description": "Optional longer description of the todo item."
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
                            "description": "Fields to update (title, description, status)."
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
        # Find all todos for this user/tool and get their IDs.  Do not pass a
        # projection here: simple collection doubles (and some Mongo-compatible
        # backends) only accept the query argument.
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
        todos = list(cursor)
        todos.sort(key=lambda doc: self._coerce_todo_id(doc.get("todo_id")) or 0)

        return {
            "status_code": 200,
            "todos": todos,
            "count": len(todos),
        }

    def _create(self, title: str, description: Optional[str] = "") -> Dict[str, Any]:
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
            "description": description or "",
            "status": "open",
            "created_at": now,
            "updated_at": now,
        }
        self.collection.insert_one(doc)
        return {
            "status_code": 201,
            "todo_id": todo_id,
            "todo": doc,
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

        return {"status_code": 200, "todo": doc}

    def _update(
        self,
        todo_id: Optional[Any],
        updates: Optional[Dict[str, Any]] = None,
        title: Optional[str] = None,
        description: Optional[str] = None,
        status: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Update fields on a todo by ID.

        ``updates`` is the preferred argument (a mapping of field names to new
        values).  The individual keyword arguments are accepted for backwards
        compatibility with callers that used the old title-only interface.
        """
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return {"status_code": 400, "error": "todo_id must be a positive integer."}

        fields: Dict[str, Any] = {}
        if isinstance(updates, dict):
            fields.update(updates)
        if title is not None:
            fields["title"] = title
        if description is not None:
            fields["description"] = description
        if status is not None:
            fields["status"] = status

        # Never allow callers to rewrite identity/ownership fields.
        fields = {
            key: value
            for key, value in fields.items()
            if key in self._UPDATABLE_FIELDS
        }

        if "title" in fields:
            fields["title"] = (fields["title"] or "").strip()
            if not fields["title"]:
                return {"status_code": 400, "error": "Title is required."}

        if not fields:
            return {"status_code": 400, "error": "No valid fields provided to update."}

        fields["updated_at"] = datetime.now()
        result = self.collection.update_one(
            {"user_id": self.user_id, "tool_id": self.tool_id, "todo_id": parsed_todo_id},
            {"$set": fields}
        )

        if result.matched_count == 0:
            return {
                "status_code": 404,
                "error": f"Todo with ID {parsed_todo_id} not found.",
            }

        doc = self.collection.find_one({
            "user_id": self.user_id,
            "tool_id": self.tool_id,
            "todo_id": parsed_todo_id
        })
        return {
            "status_code": 200,
            "todo": doc,
            "message": f"Todo {parsed_todo_id} updated.",
        }

    def _complete(self, todo_id: Optional[Any]) -> Dict[str, Any]:
        """Mark a todo as completed."""
        parsed_todo_id = self._coerce_todo_id(todo_id)
        if parsed_todo_id is None:
            return {"status_code": 400, "error": "todo_id must be a positive integer."}

        result = self.collection.update_one(
            {"user_id": self.user_id, "tool_id": self.tool_id, "todo_id": parsed_todo_id},
            {"$set": {"status": "completed", "updated_at": datetime.now()}}
        )

        if result.matched_count == 0:
            return {
                "status_code": 404,
                "error": f"Todo with ID {parsed_todo_id} not found.",
            }

        return {
            "status_code": 200,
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
            "message": f"Todo {parsed_todo_id} deleted.",
        }

    def _to_legacy_string(self, normalized_action: str, result: Dict[str, Any]) -> str:
        """Render a dict result as the old human-readable string response."""
        if result.get("status_code", 200) >= 400:
            return result.get("error", "Error")

        if normalized_action == "todo_list":
            todos = result.get("todos") or []
            if not todos:
                return "No todos found."
            lines = ["Todos:"]
            for doc in todos:
                lines.append(
                    f"[{doc.get('todo_id')}] "
                    f"{doc.get('title', 'Untitled')} "
                    f"({doc.get('status', 'open')})"
                )
            return "\n".join(lines)

        if normalized_action == "todo_get":
            doc = result.get("todo") or {}
            return (
                f"Todo [{doc.get('todo_id')}]:\n"
                f"Title: {doc.get('title', 'Untitled')}\n"
                f"Status: {doc.get('status', 'open')}"
            )

        return result.get("message", "OK")
