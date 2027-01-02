"""Customer questions: list, show, answer, withdraw (spec 13 section 6)."""

from typing import Annotated, Any

from fastapi import APIRouter, Query, Request

from masterba.api.deps import checked
from masterba.api.roles import Approver, Signed, Store, Viewer
from masterba.api.routes_drs import auto_propagation
from masterba.api.schemas import AnswerBody
from masterba.models import Question
from masterba.models.enums import QuestionStatus
from masterba.questions.answer import answer_question, withdraw_question
from masterba.trace_store import ProjectStore, get_decision_record, get_question, list_questions

router = APIRouter(prefix="/api/projects/{pid}/questions")


def _view(store: ProjectStore, question: Question) -> dict[str, Any]:
    dr = get_decision_record(store, question.dr_id) if question.dr_id else None
    return {
        "question": question.model_dump(mode="json"),
        "dr": dr.model_dump(mode="json") if dr else None,
    }


@router.get("", dependencies=[Viewer])
def list_all(store: Store, status: Annotated[QuestionStatus | None, Query()] = None) -> list[Any]:
    found = [q for q in list_questions(store) if status in (None, q.status)]
    return [q.model_dump(mode="json") for q in found]


@router.get("/{question_id}", dependencies=[Viewer])
def read(store: Store, question_id: str) -> dict[str, Any]:
    checked("question", question_id)
    return _view(store, get_question(store, question_id))


@router.post("/{question_id}/answer")
def answer(
    request: Request, store: Store, question_id: str, body: AnswerBody, user: Signed
) -> dict[str, Any]:
    checked("question", question_id)
    # The recorded name is the signed-in user, never a field the client sends.
    answered = answer_question(
        store,
        question_id,
        body.answer,
        user.name,
        body.source,
        waive=body.waive,
        accept_injection=body.accept_injection,
    )
    extra = auto_propagation(request, store, answered.dr_id, user) if answered.dr_id else {}
    return {**_view(store, answered), **extra}


@router.post("/{question_id}/withdraw", dependencies=[Approver])
def withdraw(store: Store, question_id: str) -> dict[str, Any]:
    checked("question", question_id)
    return _view(store, withdraw_question(store, question_id))
