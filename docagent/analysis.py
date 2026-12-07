"""Analyse statique d'un projet Python avec le module ast.

Le code analysé n'est jamais importé ni exécuté : on le lit comme du texte
structuré, ce qui permet d'analyser sans risque un dépôt inconnu.
"""

from __future__ import annotations

import ast
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import config


@dataclass
class CodeElement:
    """Une fonction, une méthode ou une classe du projet."""

    qualname: str          # ex. Compte.deposer
    name: str
    kind: str              # fonction | methode | classe
    file: str              # chemin relatif, séparateur /
    lineno: int
    end_lineno: int
    params: list[str]      # paramètres réels (sans self/cls)
    signature: str
    docstring: str
    source: str
    returns: str = ""
    is_public: bool = True
    decorators: list[str] = field(default_factory=list)
    variadic: list[str] = field(default_factory=list)   # *args / **kwargs

    @property
    def key(self) -> str:
        return f"{self.file}::{self.qualname}"

    @property
    def has_docstring(self) -> bool:
        return bool(self.docstring.strip())

    def to_dict(self, with_source: bool = True) -> dict:
        data = asdict(self)
        data["key"] = self.key
        data["has_docstring"] = self.has_docstring
        if not with_source:
            data.pop("source")
        return data


@dataclass
class ProjectAnalysis:
    root: str
    files: list[str]
    elements: list[CodeElement]
    imports: dict[str, list[str]]       # module -> modules internes importés
    errors: list[dict]                  # fichiers illisibles

    def element(self, key: str) -> CodeElement | None:
        for el in self.elements:
            if el.key == key:
                return el
        return None

    def stats(self) -> dict:
        callables = [e for e in self.elements if e.kind != "classe"]
        public = [e for e in self.elements if e.is_public]
        documented_public = [e for e in public if e.has_docstring]
        return {
            "fichiers": len(self.files),
            "fonctions": sum(e.kind == "fonction" for e in self.elements),
            "methodes": sum(e.kind == "methode" for e in self.elements),
            "classes": sum(e.kind == "classe" for e in self.elements),
            "elements": len(self.elements),
            "documentes": sum(e.has_docstring for e in self.elements),
            "couverture": round(100 * sum(e.has_docstring for e in self.elements) / len(self.elements), 1)
            if self.elements else 0.0,
            "couverture_publique": round(100 * len(documented_public) / len(public), 1) if public else 0.0,
            "fonctions_et_methodes": len(callables),
            "fichiers_en_erreur": len(self.errors),
        }


# --------------------------------------------------------------------------- #
# Extraction
# --------------------------------------------------------------------------- #

def function_params(node: ast.FunctionDef | ast.AsyncFunctionDef, is_method: bool = False) -> list[str]:
    """Paramètres réels. Pour une méthode, le premier paramètre (self / cls) est ignoré."""
    a = node.args
    positional = [x.arg for x in a.posonlyargs + a.args]
    is_static = any(_decorator_name(d) == "staticmethod" for d in node.decorator_list)
    if is_method and not is_static and positional and positional[0] in ("self", "cls", "mcs", "metacls"):
        positional = positional[1:]
    names = positional + [x.arg for x in a.kwonlyargs]
    if a.vararg:
        names.append(a.vararg.arg)
    if a.kwarg:
        names.append(a.kwarg.arg)
    return names


def variadic_params(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    """Noms de *args et **kwargs (leur documentation est facultative)."""
    return [x.arg for x in (node.args.vararg, node.args.kwarg) if x is not None]


def _decorator_name(d: ast.AST) -> str:
    target = d.func if isinstance(d, ast.Call) else d
    return target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")


def node_signature(node: ast.AST) -> str:
    if isinstance(node, ast.ClassDef):
        bases = ", ".join(ast.unparse(b) for b in node.bases)
        return f"class {node.name}({bases})" if bases else f"class {node.name}"
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return f"{prefix} {node.name}({ast.unparse(node.args)}){ret}"


def extract_elements(source: str, rel_path: str) -> list[CodeElement]:
    """Fonctions, méthodes et classes d'un fichier (les fonctions imbriquées sont ignorées)."""
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    out: list[CodeElement] = []

    def segment(node: ast.AST) -> str:
        start = min([d.lineno for d in getattr(node, "decorator_list", [])] + [node.lineno])
        return "".join(lines[start - 1:node.end_lineno])

    def visit(parent: ast.AST, prefix: str, in_class: bool) -> None:
        for child in ast.iter_child_nodes(parent):
            if isinstance(child, ast.ClassDef):
                qual = prefix + child.name
                out.append(_make(child, qual, "classe", rel_path, segment(child)))
                visit(child, qual + ".", True)
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qual = prefix + child.name
                kind = "methode" if in_class else "fonction"
                out.append(_make(child, qual, kind, rel_path, segment(child)))

    visit(tree, "", False)
    return out


def _make(node, qual, kind, rel_path, source) -> CodeElement:
    is_func = kind != "classe"
    return CodeElement(
        qualname=qual,
        name=node.name,
        kind=kind,
        file=rel_path,
        lineno=node.lineno,
        end_lineno=node.end_lineno,
        params=function_params(node, kind == "methode") if is_func else [],
        signature=node_signature(node),
        docstring=ast.get_docstring(node) or "",
        source=source,
        returns=ast.unparse(node.returns) if is_func and node.returns else "",
        is_public=not node.name.startswith("_") or (node.name.startswith("__") and node.name.endswith("__")),
        decorators=[ast.unparse(d) for d in node.decorator_list],
        variadic=variadic_params(node) if is_func else [],
    )


def internal_imports(source: str, module: str, known_modules: set[str]) -> list[str]:
    """Modules du projet importés par un module (graphe de dépendances)."""
    tree = ast.parse(source)
    package = module.rsplit(".", 1)[0] if "." in module else ""
    found: set[str] = set()
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = package.split(".") if package else []
                parts = parts[: len(parts) - (node.level - 1)] if node.level > 1 else parts
                base = ".".join(p for p in parts + ([base] if base else []) if p)
            names = [base] + [f"{base}.{a.name}" if base else a.name for a in node.names]
        for name in names:
            while name:
                if name in known_modules and name != module:
                    found.add(name)
                    break
                name = name.rsplit(".", 1)[0] if "." in name else ""
    return sorted(found)


# --------------------------------------------------------------------------- #
# Parcours du projet
# --------------------------------------------------------------------------- #

def iter_python_files(root: Path, include_tests: bool = False) -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in config.EXCLUDED_DIRS
            and not d.startswith(".")
            and (include_tests or d.lower() not in config.TEST_DIRS)
        )
        for fn in sorted(filenames):
            if not fn.endswith(".py"):
                continue
            if not include_tests and (fn.startswith("test_") or fn.endswith("_test.py") or fn == "conftest.py"):
                continue
            path = Path(dirpath) / fn
            if path.is_symlink():
                continue
            files.append(path)
            if len(files) >= config.MAX_PY_FILES:
                return files
    return files


def module_name(rel_path: str) -> str:
    mod = rel_path[:-3].replace("/", ".")
    return mod[: -len(".__init__")] if mod.endswith(".__init__") else mod


def analyze_project(root: str | Path, include_tests: bool = False) -> ProjectAnalysis:
    root = Path(root).resolve()
    paths = iter_python_files(root, include_tests)
    rel_paths = [p.relative_to(root).as_posix() for p in paths]
    known = {module_name(r) for r in rel_paths}

    elements: list[CodeElement] = []
    imports: dict[str, list[str]] = {}
    errors: list[dict] = []
    ok_files: list[str] = []

    for path, rel in zip(paths, rel_paths):
        try:
            if path.stat().st_size > config.MAX_FILE_BYTES:
                raise ValueError("fichier trop volumineux")
            source = path.read_text(encoding="utf-8")
            elements.extend(extract_elements(source, rel))
            imports[module_name(rel)] = internal_imports(source, module_name(rel), known)
            ok_files.append(rel)
        except (SyntaxError, UnicodeDecodeError, ValueError, RecursionError) as exc:
            errors.append({"fichier": rel, "erreur": f"{type(exc).__name__}: {exc}"})

    return ProjectAnalysis(str(root), ok_files, elements, imports, errors)


def dependency_mermaid(analysis: ProjectAnalysis, max_edges: int = 60) -> str:
    """Diagramme Mermaid des dépendances internes (affichable dans l'interface)."""
    lines = ["flowchart LR"]
    edges = 0
    for mod, deps in sorted(analysis.imports.items()):
        for dep in deps:
            a, b = mod.replace(".", "_"), dep.replace(".", "_")
            lines.append(f'    {a}["{mod}"] --> {b}["{dep}"]')
            edges += 1
            if edges >= max_edges:
                return "\n".join(lines)
    if edges == 0:
        lines.append('    vide["Aucune dépendance interne"]')
    return "\n".join(lines)
