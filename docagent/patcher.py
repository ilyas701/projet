"""Application des docstrings acceptées par l'utilisateur.

Rien n'est écrit dans le dépôt analysé : on produit un patch (format diff
unifié) que l'utilisateur télécharge et applique avec `git apply`, après relecture.
"""

from __future__ import annotations

import ast
import difflib
from pathlib import Path


def _find_node(tree: ast.AST, qualname: str):
    node = tree
    for part in qualname.split("."):
        nxt = None
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and child.name == part:
                nxt = child
                break
        if nxt is None:
            return None
        node = nxt
    return node


def _format_docstring(docstring: str, indent: str) -> list[str]:
    text = docstring.strip().replace('"""', '\\"\\"\\"')
    lines = text.splitlines() or [""]
    if len(lines) == 1:
        return [f'{indent}"""{lines[0]}"""\n']
    out = [f'{indent}"""{lines[0]}\n']
    for line in lines[1:]:
        out.append(f"{indent}{line}\n" if line.strip() else "\n")
    out.append(f'{indent}"""\n')
    return out


def apply_docstring(source: str, qualname: str, docstring: str) -> str:
    """Insère ou remplace la docstring de `qualname` dans le texte d'un fichier."""
    tree = ast.parse(source)
    node = _find_node(tree, qualname)
    if node is None:
        raise KeyError(f"élément introuvable : {qualname}")
    if not node.body:
        raise ValueError("corps vide")
    first = node.body[0]
    if first.lineno == node.lineno:
        raise ValueError("définition sur une seule ligne : modification manuelle nécessaire")
    lines = source.splitlines(keepends=True)
    indent = " " * first.col_offset
    new_doc = _format_docstring(docstring, indent)
    is_doc = (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
    )
    if is_doc:
        lines[first.lineno - 1:first.end_lineno] = new_doc
    else:
        lines[first.lineno - 1:first.lineno - 1] = new_doc
    result = "".join(lines)
    ast.parse(result)  # garantit que le fichier reste valide
    return result


def make_patch(root: str | Path, items: list[dict]) -> dict:
    """items : [{file, qualname, docstring}] -> {"patch": str, "fichiers": [...], "erreurs": [...]}."""
    root = Path(root)
    by_file: dict[str, list[dict]] = {}
    for it in items:
        by_file.setdefault(it["file"], []).append(it)

    diffs, changed, errors = [], [], []
    for rel, edits in sorted(by_file.items()):
        path = (root / rel).resolve()
        if root.resolve() not in path.parents:
            errors.append({"fichier": rel, "erreur": "chemin hors du projet"})
            continue
        original = path.read_text(encoding="utf-8")
        text = original
        for ed in edits:
            try:
                text = apply_docstring(text, ed["qualname"], ed["docstring"])
            except (KeyError, ValueError, SyntaxError) as exc:
                errors.append({"fichier": rel, "element": ed["qualname"], "erreur": str(exc)})
        if text != original:
            changed.append(rel)
            diffs.append("".join(difflib.unified_diff(
                original.splitlines(keepends=True), text.splitlines(keepends=True),
                fromfile=f"a/{rel}", tofile=f"b/{rel}",
            )))
    return {"patch": "".join(diffs), "fichiers": changed, "erreurs": errors}
