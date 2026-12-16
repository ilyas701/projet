"""API REST de DocAgent (FastAPI).

Lancer : uvicorn api.main:app  (sans --reload : il redémarre le serveur quand un projet est décompressé dans .docagent/)
Documentation interactive : http://localhost:8000/docs
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from docagent import __version__, config
from docagent.agent import DocAgent
from docagent.repo_loader import LoadError

logging.basicConfig(
    level=logging.INFO,
    format='{"time": "%(asctime)s", "level": "%(levelname)s", "logger": "%(name)s", "message": "%(message)s"}',
)
log = logging.getLogger("docagent.api")

app = FastAPI(
    title="DocAgent API",
    version=__version__,
    description="Agent de documentation automatique : docstrings (modèle CodeT5 fine-tuné), "
                "détection des écarts code/documentation et questions-réponses sur le code (RAG).",
)
agent = DocAgent()


@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    if request.url.path.startswith("/app"):
        # le navigateur revalide l'interface à chaque visite : pas de vieille version en cache
        response.headers["Cache-Control"] = "no-cache"
    log.info("%s %s -> %s (%.0f ms)", request.method, request.url.path, response.status_code,
             (time.perf_counter() - start) * 1000)
    return response


# --------------------------------------------------------------------------- #
# Schémas
# --------------------------------------------------------------------------- #

class AnalyzeRequest(BaseModel):
    repo_url: str | None = Field(None, examples=["https://github.com/pallets/click"])
    local_path: str | None = Field(None, description="Dossier local (si DOCAGENT_ALLOW_LOCAL=1)")
    base_ref: str | None = Field(None, description="Commit de référence pour le mode incrémental, ex. HEAD~1")


class DocstringRequest(BaseModel):
    key: str = Field(..., examples=["bank/fees.py::compute_fee"])


class AskRequest(BaseModel):
    question: str = Field(..., min_length=3, examples=["Où sont calculés les frais d'un virement ?"])
    k: int = Field(5, ge=1, le=20)


class PatchItem(BaseModel):
    file: str
    qualname: str
    docstring: str


class PatchRequest(BaseModel):
    items: list[PatchItem] = Field(..., min_length=1)


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

@app.get("/health")
def health() -> dict:
    return {"status": "ok", "version": __version__, **agent.status()}


@app.post("/analyze")
def analyze(req: AnalyzeRequest) -> dict:
    if bool(req.repo_url) == bool(req.local_path):
        raise HTTPException(422, "Donnez soit repo_url, soit local_path.")
    try:
        if req.repo_url:
            ctx = agent.analyze("git", req.repo_url, req.base_ref)
        else:
            ctx = agent.analyze("local", req.local_path, req.base_ref)
    except LoadError as exc:
        raise HTTPException(400, str(exc)) from exc
    return ctx.summary()


@app.post("/analyze/upload")
async def analyze_upload(file: UploadFile = File(...)) -> dict:
    if not (file.filename or "").lower().endswith(".zip"):
        raise HTTPException(400, "Envoyez une archive .zip.")
    data = await file.read(config.MAX_ZIP_BYTES + 1)
    try:
        ctx = agent.analyze("zip", data)
    except LoadError as exc:
        raise HTTPException(400, str(exc)) from exc
    return ctx.summary()


@app.post("/analyze/demo")
def analyze_demo() -> dict:
    """Analyse le projet bancaire de démonstration (pratique pour une présentation)."""
    return agent.analyze("demo", None).summary()


@app.get("/projects/{project_id}")
def project(project_id: str) -> dict:
    return _ctx(project_id).summary()


@app.get("/projects/{project_id}/elements")
def elements(
    project_id: str,
    missing_only: bool = Query(False, description="Seulement les éléments sans docstring"),
    with_source: bool = Query(True),
) -> list[dict]:
    els = _ctx(project_id).analysis.elements
    if missing_only:
        els = [e for e in els if not e.has_docstring]
    return [e.to_dict(with_source=with_source) for e in els]


@app.get("/projects/{project_id}/issues")
def issues(project_id: str) -> list[dict]:
    return [i.to_dict() for i in _ctx(project_id).issues]


@app.post("/projects/{project_id}/docstring")
def docstring(project_id: str, req: DocstringRequest) -> dict:
    try:
        return agent.propose_docstring(project_id, req.key).to_dict()
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/projects/{project_id}/ask")
def ask(project_id: str, req: AskRequest) -> dict:
    try:
        return agent.ask(project_id, req.question, req.k)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/projects/{project_id}/patch")
def patch(project_id: str, req: PatchRequest) -> dict:
    try:
        return agent.patch(project_id, [i.model_dump() for i in req.items])
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


# --------------------------------------------------------------------------- #
# Interface web (dossier frontend/, servie par la même API)
# --------------------------------------------------------------------------- #

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

if FRONTEND_DIR.is_dir():
    app.mount("/app", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")

    @app.get("/", include_in_schema=False)
    def home() -> RedirectResponse:
        return RedirectResponse("/app/")


def _ctx(project_id: str):
    try:
        return agent._get(project_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
