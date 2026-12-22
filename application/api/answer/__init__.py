from flask import Blueprint

from application.api import api
from application.api.answer import routes as _answer_routes
from application.api.answer.routes.answer import AnswerResource
from application.api.answer.routes.base import answer_ns
from application.api.answer.routes.stream import StreamResource


answer = Blueprint("answer", __name__)

api.add_namespace(answer_ns)


def init_answer_routes():
    api.add_resource(StreamResource, "/stream")
    api.add_resource(AnswerResource, "/api/answer")


init_answer_routes()

# The ``application.api.answer.routes.answer`` submodule shadows the ``answer``
# attribute of its parent package, so ``from application.api.answer.routes import
# answer`` would resolve to the submodule instead of the Blueprint. Re-bind the
# Blueprint there to keep that (pre answer-routes-restructure) import path working.
_answer_routes.answer = answer
