"""Prétraitement du texte partagé entre l'entraînement et l'inférence.

Le modèle doit voir exactement le même format de code pendant l'entraînement
(training/prepare_data.py) et pendant l'utilisation (docagent/docgen.py) :
ce module est donc la seule source de vérité pour ce format.
"""

from __future__ import annotations

import ast
import re

_TRIPLE_QUOTED = re.compile(r'^\s*[rRbBuU]{0,2}("""|\'\'\')(.*?)\1\s*\n?', re.DOTALL)
_WS = re.compile(r"\s+")
_COMMENT = re.compile(r"(?m)^\s*#.*$")
_REST_FIELD = re.compile(r"^\s*(:param|:type|:return|:rtype|:raises|@param|@return|Args:|Returns:|Raises:)")


def strip_docstring(code: str) -> str:
    """Retire la docstring d'une fonction ou d'une classe, sans exécuter le code.

    Essaie d'abord avec ast (précis), puis avec une expression régulière
    si le code ne se parse pas (par exemple du Python 2 dans les données).
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        tree = None
    if tree is not None and tree.body and isinstance(
        tree.body[0], (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    ):
        node = tree.body[0]
        first = node.body[0] if node.body else None
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            lines = code.splitlines(keepends=True)
            start, end = first.lineno - 1, first.end_lineno
            return "".join(lines[:start] + lines[end:])
        return code
    # Repli : supprimer la première chaîne triple après la ligne « def ... : »
    head, sep, rest = code.partition(":\n")
    if not sep:
        return code
    return head + sep + _TRIPLE_QUOTED.sub("", rest, count=1)


def normalize_code(code: str, max_chars: int = 4000) -> str:
    """Format d'entrée du modèle : code sans docstring ni commentaires, espaces compactés."""
    code = strip_docstring(code)
    code = _COMMENT.sub("", code)
    code = _WS.sub(" ", code).strip()
    return code[:max_chars]


def clean_summary(docstring: str, max_words: int = 48) -> str:
    """Cible d'entraînement : premier paragraphe de la docstring, sans champs :param:/Args:."""
    if not docstring:
        return ""
    paragraph = []
    for line in docstring.strip().splitlines():
        if not line.strip():
            if paragraph:
                break
            continue
        if _REST_FIELD.match(line):
            break
        paragraph.append(line.strip())
    text = _WS.sub(" ", " ".join(paragraph)).strip()
    words = text.split()
    if len(words) > max_words:
        text = " ".join(words[:max_words])
    return text


def first_sentence(text: str) -> str:
    """Première phrase d'un texte (utile pour comparer des résumés)."""
    text = _WS.sub(" ", text or "").strip()
    match = re.search(r"(.+?[.!?])(\s|$)", text)
    return match.group(1) if match else text


def split_identifier(name: str) -> str:
    """calculerFrais / calculer_frais -> 'calculer frais' (aide la recherche du RAG)."""
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    return _WS.sub(" ", name.replace("_", " ")).strip().lower()
