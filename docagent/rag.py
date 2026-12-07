"""RAG (Retrieval-Augmented Generation) sur le code du projet.

1. Indexation : chaque fonction / classe devient un « chunk » (morceau de texte),
   transformé en embedding (vecteur qui représente son sens) et rangé dans ChromaDB.
2. Recherche : la question est transformée en embedding, ChromaDB renvoie les
   chunks les plus proches.
3. Réponse : l'agent présente les éléments trouvés (fichier, ligne, résumé).
   Le résumé vient de la docstring existante, sinon de notre modèle.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from . import config
from .analysis import CodeElement
from .textproc import first_sentence, split_identifier

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Embeddings
# --------------------------------------------------------------------------- #

class Embedder:
    """sentence-transformers si disponible, sinon un repli sans téléchargement (hachage)."""

    def __init__(self, model_name: str | None = None, allow_download: bool = True):
        self.model_name = model_name or config.EMBEDDING_MODEL
        self.kind = "hachage"
        self._model = None
        if allow_download:
            try:
                from sentence_transformers import SentenceTransformer

                self._model = SentenceTransformer(self.model_name)
                self.kind = "sentence-transformers"
            except Exception as exc:
                log.warning("Embeddings sentence-transformers indisponibles (%s) : repli par hachage.", exc)
        if self._model is None:
            from sklearn.feature_extraction.text import HashingVectorizer

            self._hasher = HashingVectorizer(
                n_features=1024, alternate_sign=False, ngram_range=(1, 2),
                analyzer="word", token_pattern=r"[A-Za-zÀ-ÿ0-9]{2,}", norm="l2",
            )

    @property
    def name(self) -> str:
        return self.model_name if self.kind == "sentence-transformers" else "HashingVectorizer (repli)"

    def encode(self, texts: list[str]) -> list[list[float]]:
        if self._model is not None:
            vecs = self._model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
            return np.asarray(vecs, dtype=float).tolist()
        prepared = [_expand_identifiers(t) for t in texts]
        return self._hasher.transform(prepared).toarray().tolist()


def _expand_identifiers(text: str) -> str:
    """Ajoute la forme « mots séparés » des identifiants (calculer_frais -> calculer frais)."""
    idents = re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", text)
    return text + " " + " ".join(split_identifier(i) for i in idents)


# --------------------------------------------------------------------------- #
# Chunks
# --------------------------------------------------------------------------- #

def chunk_text(el: CodeElement, max_source_chars: int = 1500) -> str:
    kind = {"fonction": "Fonction", "methode": "Méthode", "classe": "Classe"}[el.kind]
    parts = [
        f"{kind} {el.qualname} ({split_identifier(el.name)}) dans {el.file}",
        el.signature,
    ]
    if el.docstring:
        parts.append(el.docstring)
    parts.append(el.source[:max_source_chars])
    return "\n".join(parts)


@dataclass
class Hit:
    key: str
    qualname: str
    file: str
    lineno: int
    kind: str
    score: float
    summary: str
    summary_source: str     # docstring | modele | gabarit
    signature: str
    source: str

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------- #
# Index
# --------------------------------------------------------------------------- #

class CodeIndex:
    """Base vectorielle ChromaDB d'un projet (persistée sur disque)."""

    def __init__(self, project_id: str, embedder: Embedder, persist_dir: Path | None = None):
        import chromadb

        self.project_id = project_id
        self.embedder = embedder
        path = Path(persist_dir or config.WORK_DIR / "chroma")
        path.mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(path=str(path))
        name = "p_" + hashlib.sha1(project_id.encode()).hexdigest()[:20]
        try:
            self._client.delete_collection(name)
        except Exception:
            pass
        self._col = self._client.create_collection(name=name, metadata={"hnsw:space": "cosine"})
        self._elements: dict[str, CodeElement] = {}

    def add(self, elements: list[CodeElement], batch: int = 64) -> int:
        for i in range(0, len(elements), batch):
            chunk = elements[i: i + batch]
            texts = [chunk_text(e) for e in chunk]
            self._col.add(
                ids=[e.key for e in chunk],
                documents=texts,
                embeddings=self.embedder.encode(texts),
                metadatas=[{"qualname": e.qualname, "file": e.file, "lineno": e.lineno, "kind": e.kind} for e in chunk],
            )
            for e in chunk:
                self._elements[e.key] = e
        return len(self._elements)

    def search(self, question: str, k: int = 5) -> list[tuple[CodeElement, float]]:
        if not self._elements:
            return []
        res = self._col.query(query_embeddings=self.embedder.encode([question]), n_results=min(k, len(self._elements)))
        out = []
        for key, dist in zip(res["ids"][0], res["distances"][0]):
            el = self._elements.get(key)
            if el is not None:
                out.append((el, round(1 - float(dist), 3)))
        return out


def summarize_hit(el: CodeElement, model=None) -> tuple[str, str]:
    """Résumé d'un élément trouvé : docstring existante, sinon notre modèle, sinon gabarit."""
    if el.docstring:
        return first_sentence(el.docstring), "docstring"
    if model is not None:
        s = model.summarize(el.source)
        if s.text:
            return s.text, s.source
    from .docgen import template_summary

    return template_summary(el), "gabarit"


def answer(question: str, index: CodeIndex, k: int = 5, model=None) -> dict:
    found = index.search(question, k)
    hits = []
    for el, score in found:
        summary, src = summarize_hit(el, model)
        hits.append(Hit(el.key, el.qualname, el.file, el.lineno, el.kind, score, summary, src, el.signature, el.source))
    if not hits:
        text = "Aucun élément du projet ne correspond à la question."
    else:
        best = hits[0]
        text = (f"L'élément le plus pertinent est « {best.qualname} » ({best.file}, ligne {best.lineno}) : "
                f"{best.summary}")
        if len(hits) > 1:
            text += " Autres pistes : " + ", ".join(f"« {h.qualname} »" for h in hits[1:3]) + "."
    return {"question": question, "reponse": text, "resultats": [h.to_dict() for h in hits]}
