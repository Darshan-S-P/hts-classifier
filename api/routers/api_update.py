"""Versions of the schedule: what each one changed, and which one is live. The update itself is a GitHub workflow,
.github/workflows/update.yml: it runs longer than a hosted function may."""
import os
from pathlib import Path
from typing import Annotated, List, Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, StringConstraints

from ..database.database import engine
from ..services import duty_programs, schedule_update
from .login import login

PAGE = Path(__file__).with_name("update_page.html")


def from_page(x_hts_update: str = Header()):
    """Browsers send the login along with forms on other sites, but not this header."""


router = APIRouter(tags=["Update"], dependencies=[Depends(login("UPDATE_PASSWORD", "HTS update"))])


@router.get("", response_class=FileResponse)
def page():
    return FileResponse(PAGE, media_type="text/html")


@router.get("/status")
def status():
    owner, repo = os.getenv("VERCEL_GIT_REPO_OWNER"), os.getenv("VERCEL_GIT_REPO_SLUG")
    return {"workflow": f"https://github.com/{owner}/{repo}/actions/workflows/update.yml" if owner and repo else None,
            "versions": schedule_update.versions()}


class Decision(BaseModel):
    wording: Annotated[str, StringConstraints(min_length=1, max_length=600)]
    kind: Literal[duty_programs.KINDS]
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    certain: List[Annotated[str, StringConstraints(pattern=r"^\d{2,10}$")]] = Field(default=[], max_length=100)


@router.post("/programs", dependencies=[Depends(from_page)])
def decide(decision: Decision):
    with engine.connect() as conn:
        duty_programs.decide(conn, **decision.model_dump())
    return {"done": True}


class HeadingDecision(BaseModel):
    wording: Annotated[str, StringConstraints(min_length=1, max_length=700)]
    needs: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    usual: bool


@router.post("/headings", dependencies=[Depends(from_page)])
def decide_heading(decision: HeadingDecision):
    with engine.connect() as conn:
        duty_programs.decide_heading(conn, **decision.model_dump())
    return {"done": True}


def _do(action, document_id: int):
    try:
        action(document_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"done": True}


@router.post("/{document_id}/activate", dependencies=[Depends(from_page)])
def activate(document_id: int):
    return _do(schedule_update.activate, document_id)


@router.delete("/{document_id}", dependencies=[Depends(from_page)])
def discard(document_id: int):
    return _do(schedule_update.discard, document_id)
