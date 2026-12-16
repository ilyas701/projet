"""Génération de docstrings avec notre modèle CodeT5-small fine-tuné.

Répartition du travail, pour éviter les hallucinations :
- le modèle écrit uniquement la phrase de résumé (ce qu'il a appris à faire) ;
- les sections Args / Returns sont construites à partir de la vraie signature,
  donc l'agent ne peut pas inventer ou oublier un paramètre.

Comme les données d'entraînement, les docstrings produites sont en anglais
(convention des projets Python) ; les descriptions à remplir sont marquées
« TODO: describe. ».

Si le modèle n'est pas encore entraîné (dossier models/ absent), un mode
« gabarit » produit un résumé à partir du nom de la fonction, pour que
l'application reste utilisable. La réponse indique toujours le mode utilisé.
"""

from __future__ import annotations

import logging
import math
import threading
from dataclasses import asdict, dataclass, field

from . import config
from .analysis import CodeElement
from .drift import documented_params
from .textproc import normalize_code, split_identifier

log = logging.getLogger(__name__)

PLACEHOLDER = "TODO: describe."


@dataclass
class Summary:
    text: str
    source: str               # "modele" ou "gabarit"
    confidence: float | None  # probabilité moyenne des tokens générés (0-1)


@dataclass
class DocstringProposal:
    key: str
    qualname: str
    file: str
    docstring: str
    summary: str
    source: str
    confidence: float | None
    attempts: int
    problems: list[str] = field(default_factory=list)
    valid: bool = True

    def to_dict(self) -> dict:
        return asdict(self)


class SummaryModel:
    """Charge le modèle fine-tuné à la demande (une seule fois, partagé entre requêtes)."""

    def __init__(self, model_dir=None):
        self.model_dir = model_dir or config.MODEL_DIR
        self._model = None
        self._tokenizer = None
        self._lock = threading.Lock()
        self._load_error: str | None = None

    @property
    def available(self) -> bool:
        self._ensure_loaded()
        return self._model is not None

    def status(self) -> dict:
        return {
            "dossier": str(self.model_dir),
            "charge": self.available,
            "mode": "modele" if self.available else "gabarit",
            "erreur": self._load_error,
        }

    def _ensure_loaded(self) -> None:
        if self._model is not None or self._load_error is not None:
            return
        with self._lock:
            if self._model is not None or self._load_error is not None:
                return
            if not (self.model_dir / "config.json").exists():
                self._load_error = "modèle non entraîné (config.json absent)"
                return
            try:
                from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

                try:
                    self._tokenizer = AutoTokenizer.from_pretrained(self.model_dir)
                except TypeError:  # ancien format de tokens spéciaux (transformers 5)
                    self._tokenizer = AutoTokenizer.from_pretrained(self.model_dir, additional_special_tokens=[])
                self._model = AutoModelForSeq2SeqLM.from_pretrained(self.model_dir)
                self._model.eval()
                log.info("Modèle chargé depuis %s", self.model_dir)
            except Exception as exc:  # dépendance absente, fichiers corrompus...
                self._load_error = f"{type(exc).__name__}: {exc}"
                log.warning("Modèle indisponible, mode gabarit : %s", self._load_error)

    def summarize(self, code: str, sample: bool = False) -> Summary:
        self._ensure_loaded()
        if self._model is None:
            return Summary("", "gabarit", None)
        import torch

        inputs = self._tokenizer(
            normalize_code(code), return_tensors="pt", truncation=True, max_length=config.MAX_SOURCE_TOKENS
        )
        gen_kwargs = dict(
            max_new_tokens=config.MAX_SUMMARY_TOKENS,
            max_length=None,  # évite le conflit avec max_length=20 du generation_config
            output_scores=True,
            return_dict_in_generate=True,
        )
        if sample:
            gen_kwargs.update(do_sample=True, top_p=0.9, temperature=0.8)
        else:
            gen_kwargs.update(num_beams=4, early_stopping=True)
        with torch.no_grad():
            out = self._model.generate(**inputs, **gen_kwargs)
        text = self._tokenizer.decode(out.sequences[0], skip_special_tokens=True).strip()
        confidence = None
        try:
            scores = self._model.compute_transition_scores(
                out.sequences, out.scores, getattr(out, "beam_indices", None), normalize_logits=not sample
            )[0]
            valid = scores[torch.isfinite(scores)]
            if len(valid):
                confidence = round(math.exp(float(valid.mean())), 3)
        except Exception:  # le score est un bonus, pas une condition
            pass
        return Summary(text, "modele", confidence)


def template_summary(el: CodeElement) -> str:
    """Résumé de secours construit à partir du nom (mode gabarit)."""
    words = split_identifier(el.name.strip("_")) or el.name
    if el.kind == "classe":
        return f"Class {words}."
    if el.name == "__init__":
        return "Initialize the object."
    return words[0].upper() + words[1:] + "."


def build_docstring(el: CodeElement, summary: str, existing: str = "",
                    renamed: dict[str, str] | None = None) -> str:
    """Docstring au style Google : résumé + Args/Returns tirés de la signature.

    Les descriptions déjà présentes dans une ancienne docstring sont conservées.
    `renamed` : nouveau nom -> ancien nom, pour reprendre la description d'un paramètre renommé.
    """
    summary = summary.strip() or PLACEHOLDER
    if summary[-1] not in ".!?":
        summary += "."
    summary = summary[0].upper() + summary[1:]
    if el.kind == "classe":
        return summary

    old_desc = _existing_descriptions(existing)
    for new, old in (renamed or {}).items():
        if new not in old_desc and old in old_desc:
            old_desc[new] = old_desc[old]
    annotations = _param_annotations(el)
    parts = [summary]
    if el.params:
        parts.append("")
        parts.append("Args:")
        for p in el.params:
            ann = f" ({annotations[p]})" if annotations.get(p) else ""
            parts.append(f"    {p}{ann}: {old_desc.get(p, PLACEHOLDER)}")
    if el.returns and el.returns != "None":
        parts.append("")
        parts.append("Returns:")
        parts.append(f"    {el.returns}: {old_desc.get('__returns__', PLACEHOLDER)}")
    return "\n".join(parts)


def _param_annotations(el: CodeElement) -> dict[str, str]:
    import ast

    try:
        tree = ast.parse(el.signature + ": pass")
        fn = tree.body[0]
    except SyntaxError:
        return {}
    a = fn.args
    out = {}
    for arg in a.posonlyargs + a.args + a.kwonlyargs + [x for x in (a.vararg, a.kwarg) if x]:
        if arg.annotation is not None:
            out[arg.arg] = ast.unparse(arg.annotation)
    return out


def _existing_descriptions(docstring: str) -> dict[str, str]:
    """Récupère les descriptions d'une ancienne docstring : paramètres (Google ou reST) et valeur
    de retour (clé « __returns__ »)."""
    import re

    out: dict[str, str] = {}
    if not docstring:
        return out
    # reST : « :param nom: description » et « :return: description »
    for m in re.finditer(r"^[ \t]*:param[ \t]+(?:[\w\[\], ]+[ \t]+)?(\w+)[ \t]*:[ \t]*(.+)$", docstring, re.MULTILINE):
        out.setdefault(m.group(1), m.group(2).strip())
    m = re.search(r"^[ \t]*:returns?[ \t]*:[ \t]*(.+)$", docstring, re.MULTILINE)
    if m:
        out.setdefault("__returns__", m.group(1).strip())
    # Google : section Returns (première ligne « type: description » ou « description »)
    m = re.search(r"^[ \t]*Returns?:[ \t]*\n[ \t]+(?:[\w\[\], .|]+:[ \t]*)?(.+)$", docstring, re.MULTILINE)
    if m:
        out.setdefault("__returns__", m.group(1).strip())
    # Google : « nom (type): description »
    for m in re.finditer(r"^[ \t]+(\*{0,2}\w+)[ \t]*(?:\([^)]*\))?[ \t]*:[ \t]*(.+)$", docstring, re.MULTILINE):
        out.setdefault(m.group(1).lstrip("*"), m.group(2).strip())
    return out


def validate_docstring(el: CodeElement, docstring: str, summary: str) -> list[str]:
    """Vérifications automatiques avant de proposer une docstring à l'utilisateur."""
    problems: list[str] = []
    words = summary.split()
    if len(words) < 3:
        problems.append("Résumé trop court (moins de 3 mots).")
    if len(words) > 60:
        problems.append("Résumé trop long (plus de 60 mots).")
    if words and len(set(w.lower() for w in words)) < len(words) / 2:
        problems.append("Résumé répétitif.")
    if el.kind != "classe":
        documented = documented_params(docstring) or set()
        missing = [p for p in el.params if p not in documented]
        extra = sorted(documented - set(el.params))
        if missing:
            problems.append("Paramètres non décrits : " + ", ".join(missing))
        if extra:
            problems.append("Paramètres inventés : " + ", ".join(extra))
    return problems


_DEFAULT_MODEL: SummaryModel | None = None


def default_model() -> SummaryModel:
    global _DEFAULT_MODEL
    if _DEFAULT_MODEL is None:
        _DEFAULT_MODEL = SummaryModel()
    return _DEFAULT_MODEL
