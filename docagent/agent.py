"""Orchestration de l'agent avec LangGraph.

Trois graphes :
- analyse   : charger → analyser → (historique) → détecter les écarts → indexer (RAG)
- docstring : générer → valider → régénérer si besoin (au plus 3 essais)
- question  : rechercher (RAG) → répondre
"""

from __future__ import annotations

import logging
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from . import config, drift, repo_loader
from .analysis import CodeElement, ProjectAnalysis, analyze_project, dependency_mermaid
from .docgen import (
    DocstringProposal,
    Summary,
    SummaryModel,
    build_docstring,
    default_model,
    template_summary,
    validate_docstring,
)
from .patcher import make_patch
from .rag import CodeIndex, Embedder, answer
from .textproc import clean_summary

log = logging.getLogger(__name__)


@dataclass
class ProjectContext:
    project_id: str
    root: Path
    source: str
    analysis: ProjectAnalysis
    issues: list[drift.Issue]
    index: CodeIndex | None
    journal: list[str]
    base_ref: str | None = None
    created_at: float = field(default_factory=time.time)
    owns_root: bool = True

    def summary(self) -> dict:
        return {
            "project_id": self.project_id,
            "source": self.source,
            "stats": self.analysis.stats(),
            "ecarts": drift.summarize(self.issues),
            "indexe": self.index is not None,
            "reference": self.base_ref,
            "journal": self.journal,
            "erreurs_fichiers": self.analysis.errors,
            "architecture_mermaid": dependency_mermaid(self.analysis),
        }


# --------------------------------------------------------------------------- #
# États des graphes
# --------------------------------------------------------------------------- #

class AnalysisState(TypedDict, total=False):
    source_type: str          # git | zip | local | demo
    source: Any
    base_ref: str | None
    project_id: str
    root: str
    analysis: ProjectAnalysis
    previous: dict[str, CodeElement]
    issues: list[drift.Issue]
    index: CodeIndex | None
    journal: list[str]
    error: str


class DocState(TypedDict, total=False):
    element: CodeElement
    attempts: int
    summary: Summary
    docstring: str
    problems: list[str]
    best: dict


class QAState(TypedDict, total=False):
    question: str
    k: int
    index: CodeIndex
    result: dict


def _renamed(el: CodeElement) -> dict[str, str]:
    """Paramètres probablement renommés (nouveau nom -> ancien nom), d'après les écarts détectés."""
    issues = drift.check_element(el)
    out: dict[str, str] = {}
    gone = []
    for i in issues:
        if i.type == "parametre_inexistant":
            if i.detail.get("remplacant"):
                out[i.detail["remplacant"]] = i.detail["parametre"]
            else:
                gone.append(i.detail["parametre"])
        elif i.type == "parametre_renomme_probable":
            out[i.detail["parametre"]] = i.detail["ancien_nom"]
    undocumented = [i.detail["parametre"] for i in issues if i.type == "parametre_non_documente"
                    and i.detail["parametre"] not in out]
    if len(gone) == 1 and len(undocumented) == 1:
        # un seul paramètre disparu et un seul non décrit : c'est le même, renommé
        out[undocumented[0]] = gone[0]
    return out


def _log(state: dict, msg: str) -> list[str]:
    log.info(msg)
    return [*state.get("journal", []), f"[{time.strftime('%H:%M:%S')}] {msg}"]


# --------------------------------------------------------------------------- #
# Agent
# --------------------------------------------------------------------------- #

class DocAgent:
    def __init__(self, model: SummaryModel | None = None, embedder: Embedder | None = None):
        self.model = model or default_model()
        self._embedder = embedder
        self._embedder_lock = threading.Lock()
        self.projects: dict[str, ProjectContext] = {}
        self.analysis_graph = self._build_analysis_graph()
        self.doc_graph = self._build_doc_graph()
        self.qa_graph = self._build_qa_graph()

    @property
    def embedder(self) -> Embedder:
        with self._embedder_lock:
            if self._embedder is None:
                self._embedder = Embedder(allow_download=not config.OFFLINE)
            return self._embedder

    def status(self) -> dict:
        return {
            "modele": self.model.status(),
            "embeddings": self._embedder.name if self._embedder else "non chargé (chargé à la première analyse)",
            "projets_en_memoire": len(self.projects),
        }

    # ---------------------------- graphe d'analyse ------------------------- #
    def _build_analysis_graph(self):
        def charger(state: AnalysisState) -> dict:
            try:
                kind, src = state["source_type"], state["source"]
                if kind == "git":
                    pid, root = repo_loader.load_git(src)
                elif kind == "zip":
                    pid, root = repo_loader.load_zip(src)
                elif kind == "demo":
                    pid, root = repo_loader.load_demo()
                else:
                    pid, root = repo_loader.load_local(src)
            except repo_loader.LoadError as exc:
                return {"error": str(exc), "journal": _log(state, f"Échec du chargement : {exc}")}
            return {"project_id": pid, "root": str(root), "journal": _log(state, f"Projet chargé ({kind}).")}

        def analyser(state: AnalysisState) -> dict:
            analysis = analyze_project(state["root"])
            st = analysis.stats()
            msg = (f"Analyse statique : {st['fichiers']} fichiers, {st['fonctions_et_methodes']} fonctions/méthodes, "
                   f"{st['classes']} classes, couverture {st['couverture']} %.")
            if not analysis.elements:
                return {"analysis": analysis, "error": "Aucun code Python analysable dans ce projet.",
                        "journal": _log(state, msg)}
            return {"analysis": analysis, "journal": _log(state, msg)}

        def historique(state: AnalysisState) -> dict:
            ref = state.get("base_ref")
            snap = repo_loader.snapshot_at(Path(state["root"]), ref) if ref else None
            if snap is None:
                return {"previous": {}, "journal": _log(state, f"Référence « {ref} » indisponible : comparaison ignorée.")}
            try:
                prev = analyze_project(snap)
            finally:
                shutil.rmtree(snap, ignore_errors=True)
            return {"previous": {e.key: e for e in prev.elements},
                    "journal": _log(state, f"Version de référence « {ref} » analysée ({len(prev.elements)} éléments).")}

        def ecarts(state: AnalysisState) -> dict:
            issues = drift.check_project(state["analysis"].elements, state.get("previous") or None)
            s = drift.summarize(issues)
            return {"issues": issues, "journal": _log(
                state, f"Écarts : {s['ecarts']} écarts, {s['a_verifier']} à vérifier, "
                       f"{s['docstrings_manquantes']} docstrings manquantes.")}

        def indexer(state: AnalysisState) -> dict:
            try:
                index = CodeIndex(state["project_id"], self.embedder)
                n = index.add(state["analysis"].elements)
            except Exception as exc:
                log.exception("Indexation impossible")
                return {"index": None, "journal": _log(state, f"Indexation RAG impossible : {exc}")}
            return {"index": index, "journal": _log(state, f"Index RAG : {n} éléments ({self.embedder.name}).")}

        g = StateGraph(AnalysisState)
        g.add_node("charger", charger)
        g.add_node("analyser", analyser)
        g.add_node("historique", historique)
        g.add_node("detecter_ecarts", ecarts)
        g.add_node("indexer", indexer)
        g.add_edge(START, "charger")
        g.add_conditional_edges("charger", lambda s: END if s.get("error") else "analyser")
        g.add_conditional_edges(
            "analyser",
            lambda s: END if s.get("error") else ("historique" if s.get("base_ref") else "detecter_ecarts"),
        )
        g.add_edge("historique", "detecter_ecarts")
        g.add_edge("detecter_ecarts", "indexer")
        g.add_edge("indexer", END)
        return g.compile()

    def analyze(self, source_type: str, source: Any, base_ref: str | None = None) -> ProjectContext:
        label = {"zip": "archive .zip", "demo": "projet de démonstration (banque)"}.get(source_type, source)
        state = self.analysis_graph.invoke(
            {"source_type": source_type, "source": source, "base_ref": base_ref, "journal": []}
        )
        if state.get("error"):
            raise repo_loader.LoadError(state["error"])
        ctx = ProjectContext(
            project_id=state["project_id"], root=Path(state["root"]), source=str(label),
            analysis=state["analysis"], issues=state["issues"], index=state.get("index"),
            journal=state["journal"], base_ref=base_ref, owns_root=source_type in ("git", "zip"),
        )
        self.projects[ctx.project_id] = ctx
        return ctx

    # --------------------------- graphe docstring -------------------------- #
    def _build_doc_graph(self):
        def generer(state: DocState) -> dict:
            el = state["element"]
            attempts = state.get("attempts", 0) + 1
            kept = clean_summary(el.docstring) if el.has_docstring else ""
            if kept:
                # docstring existante : on garde le résumé écrit par le développeur
                # et on corrige seulement les paramètres
                summary = Summary(kept, "docstring", None)
            else:
                summary = self.model.summarize(el.source, sample=attempts > 1) if self.model.available else None
                if summary is None or not summary.text:
                    summary = Summary(template_summary(el), "gabarit", None)
            return {"attempts": attempts, "summary": summary,
                    "docstring": build_docstring(el, summary.text, el.docstring, _renamed(el))}

        def valider(state: DocState) -> dict:
            problems = validate_docstring(state["element"], state["docstring"], state["summary"].text)
            if state["summary"].source in ("gabarit", "docstring"):
                # résumé par gabarit ou écrit par le développeur : seule la signature est vérifiée
                problems = [p for p in problems if not p.startswith("Résumé")]
            cand = {"docstring": state["docstring"], "summary": state["summary"], "problems": problems}
            best = state.get("best")
            if best is None or len(problems) < len(best["problems"]) or (
                len(problems) == len(best["problems"])
                and (cand["summary"].confidence or 0) > (best["summary"].confidence or 0)
            ):
                best = cand
            return {"problems": problems, "best": best}

        def suite(state: DocState) -> str:
            retry = (state["problems"] and state["attempts"] < config.MAX_GENERATION_ATTEMPTS
                     and state["summary"].source == "modele")
            return "generer" if retry else END

        g = StateGraph(DocState)
        g.add_node("generer", generer)
        g.add_node("valider", valider)
        g.add_edge(START, "generer")
        g.add_edge("generer", "valider")
        g.add_conditional_edges("valider", suite)
        return g.compile()

    def propose_docstring(self, project_id: str, key: str) -> DocstringProposal:
        ctx = self._get(project_id)
        el = ctx.analysis.element(key)
        if el is None:
            raise KeyError(f"Élément introuvable : {key}")
        state = self.doc_graph.invoke({"element": el, "attempts": 0})
        best = state["best"]
        return DocstringProposal(
            key=el.key, qualname=el.qualname, file=el.file, docstring=best["docstring"],
            summary=best["summary"].text, source=best["summary"].source,
            confidence=best["summary"].confidence, attempts=state["attempts"],
            problems=best["problems"], valid=not best["problems"],
        )

    # ---------------------------- graphe question -------------------------- #
    def _build_qa_graph(self):
        def repondre(state: QAState) -> dict:
            return {"result": answer(state["question"], state["index"], state.get("k", 5),
                                     self.model if self.model.available else None)}

        g = StateGraph(QAState)
        g.add_node("repondre", repondre)
        g.add_edge(START, "repondre")
        g.add_edge("repondre", END)
        return g.compile()

    def ask(self, project_id: str, question: str, k: int = 5) -> dict:
        ctx = self._get(project_id)
        if ctx.index is None:
            raise RuntimeError("Ce projet n'a pas pu être indexé : les questions sont indisponibles.")
        return self.qa_graph.invoke({"question": question, "k": k, "index": ctx.index})["result"]

    # ------------------------------- patch --------------------------------- #
    def patch(self, project_id: str, items: list[dict]) -> dict:
        return make_patch(self._get(project_id).root, items)

    def _get(self, project_id: str) -> ProjectContext:
        try:
            return self.projects[project_id]
        except KeyError:
            raise KeyError(f"Projet inconnu ou expiré : {project_id}") from None
