from flask import Blueprint

from application.api import api
from application.api.answer.routes.answer import AnswerResource
from application.api.answer.routes.base import answer_ns
from application.api.answer.routes.stream import StreamResource


answer = Blueprint("answer", __name__)

api.add_namespace(answer_ns)


def init_answer_routes():
    api.add_resource(StreamResource, "/stream")
    api.add_resource(AnswerResource, "/api/answer")


init_answer_routes()

# Backwards compatibility: keep the old ``from
# application.api.answer.routes import answer`` path returning the
# Blueprint rather than the answer route submodule.
from application.api.answer import routes  # noqa: E402

routes.answer = answer
