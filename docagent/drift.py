"""Détection des écarts entre le code et sa documentation.

Cette partie n'utilise pas de modèle : ce sont des règles déterministes,
fiables et explicables. Trois styles de docstrings sont reconnus :
Google (Args:), reStructuredText (:param x:) et NumPy (Parameters / ----------).
"""

from __future__ import annotations

import difflib
import re
from dataclasses import asdict, dataclass, field

from .analysis import CodeElement

# Types d'écarts et gravité affichée dans l'interface
ECART = "ecart"              # la documentation contredit le code
A_VERIFIER = "a_verifier"    # suspect, à confirmer par un humain
MANQUANT = "manquant"        # pas de docstring

_GOOGLE_HEADERS = re.compile(
    r"^(Args|Arguments|Parameters|Params|Keyword Args|Keyword Arguments|Other Parameters)\s*:\s*$"
)
_GOOGLE_ENTRY = re.compile(r"^\s+(\*{0,2}[A-Za-z_]\w*)\s*(\([^)]*\))?\s*:")
_REST_PARAM = re.compile(r":(?:param|parameter|arg|argument|key|keyword)\s+(?:[^:]*?\s+)?(\*{0,2}[A-Za-z_]\w*)\s*:")
_NUMPY_HEADER = re.compile(r"^(Parameters|Other Parameters)\s*$")
_NUMPY_UNDERLINE = re.compile(r"^-{3,}\s*$")
_NUMPY_ENTRY = re.compile(r"^(\*{0,2}[A-Za-z_]\w*(?:\s*,\s*\*{0,2}[A-Za-z_]\w*)*)\s*(?::.*)?$")
_IDENTIFIER = re.compile(r"(?<![\w.])([A-Za-z_][A-Za-z0-9_]{2,})(?![\w(])")
_CODE_FORMATTED = re.compile(r"(?:``|`|\*\*?|:obj:`|:data:`)([A-Za-z_][A-Za-z0-9_]*)(?:``|`|\*\*?)")


@dataclass
class Issue:
    key: str
    qualname: str
    file: str
    lineno: int
    type: str
    severity: str
    message: str
    detail: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------- #
# Lecture des paramètres documentés
# --------------------------------------------------------------------------- #

def documented_params(docstring: str) -> set[str] | None:
    """Noms de paramètres décrits dans une section dédiée, ou None s'il n'y en a pas."""
    if not docstring:
        return None
    found: set[str] = set()
    has_section = False

    # reStructuredText
    for m in _REST_PARAM.finditer(docstring):
        has_section = True
        found.add(m.group(1).lstrip("*"))

    lines = docstring.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        # Google
        if _GOOGLE_HEADERS.match(line.strip()) and not line.startswith((" ", "\t")):
            has_section = True
            i += 1
            while i < len(lines):
                cur = lines[i]
                if cur.strip() and not cur.startswith((" ", "\t")):
                    break
                m = _GOOGLE_ENTRY.match(cur)
                if m and _indent(cur) <= _min_entry_indent(lines, i):
                    found.add(m.group(1).lstrip("*"))
                i += 1
            continue
        # NumPy
        if _NUMPY_HEADER.match(line.strip()) and i + 1 < len(lines) and _NUMPY_UNDERLINE.match(lines[i + 1].strip()):
            has_section = True
            i += 2
            while i < len(lines):
                cur = lines[i]
                if i + 1 < len(lines) and cur.strip() and _NUMPY_UNDERLINE.match(lines[i + 1].strip()):
                    break  # section suivante
                if cur.strip() and not cur.startswith((" ", "\t")):
                    m = _NUMPY_ENTRY.match(cur.strip())
                    if m:
                        for name in m.group(1).split(","):
                            found.add(name.strip().lstrip("*"))
                i += 1
            continue
        i += 1
    return found if has_section else None


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _min_entry_indent(lines: list[str], idx: int) -> int:
    """Indentation des entrées d'une section Google (la plus petite après l'en-tête)."""
    j = idx
    while j > 0 and not _GOOGLE_HEADERS.match(lines[j].strip()):
        j -= 1
    indents = [_indent(x) for x in lines[j + 1: idx + 1] if x.strip()]
    return min(indents) if indents else 0


def mentions(docstring: str, name: str) -> bool:
    return re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", docstring) is not None


def _similar(a: str, b: str) -> bool:
    """Deux noms assez proches pour qu'un renommage soit probable."""
    a, b = a.strip("_"), b.strip("_")
    if a == b or a.rstrip("s") == b.rstrip("s"):
        return False
    if a.startswith(b + "_") or b.startswith(a + "_") or a.endswith("_" + b) or b.endswith("_" + a):
        return True
    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio() >= 0.8


def _code_like_words(doc: str) -> set[str]:
    """Mots de la docstring qui ressemblent à du code : `nom`, ``nom``, *nom* ou nom_avec_tiret_bas."""
    words = set(_CODE_FORMATTED.findall(doc))
    words |= {w for w in _IDENTIFIER.findall(doc) if "_" in w.strip("_")}
    return words


# --------------------------------------------------------------------------- #
# Règles
# --------------------------------------------------------------------------- #

def check_element(el: CodeElement, report_private_missing: bool = False) -> list[Issue]:
    """Écarts d'un élément, à partir de sa seule version actuelle."""
    def issue(type_, severity, message, **detail):
        return Issue(el.key, el.qualname, el.file, el.lineno, type_, severity, message, detail)

    if not el.has_docstring:
        if el.is_public or report_private_missing:
            return [issue("docstring_manquante", MANQUANT, "Aucune docstring.")]
        return []
    if el.kind == "classe" or not el.params and documented_params(el.docstring) is None:
        return []

    doc = el.docstring
    params = set(el.params)
    issues: list[Issue] = []
    documented = documented_params(doc)

    if documented is not None:
        for p in el.params:
            if p not in documented and p not in el.variadic:
                issues.append(issue(
                    "parametre_non_documente", ECART,
                    f"Le paramètre « {p} » existe dans le code mais n'est pas décrit dans la docstring.",
                    parametre=p,
                ))
        # avec **kwargs, une option documentée peut passer par kwargs : pas d'alerte
        extras = [] if "**" in el.signature else sorted(documented - params)
        for d in extras:
            close = [p for p in params if _similar(p, d)]
            msg = (f"La docstring décrit « {d} », qui n'existe plus"
                   + (f" (renommé en « {close[0]} » ?)." if close else " (paramètre supprimé ?)."))
            issues.append(issue("parametre_inexistant", ECART, msg, parametre=d, remplacant=close[0] if close else None))
        return issues

    # Pas de section dédiée : on raisonne sur les mentions dans le texte
    not_mentioned = [p for p in el.params if not mentions(doc, p)]
    mentioned = [p for p in el.params if mentions(doc, p)]
    words = _code_like_words(doc) - params
    for p in not_mentioned:
        if p in el.variadic:
            continue
        renamed_from = sorted(w for w in words if _similar(p, w))
        if renamed_from:
            issues.append(issue(
                "parametre_renomme_probable", ECART,
                f"La docstring parle de « {renamed_from[0]} » alors que le paramètre s'appelle « {p} ».",
                parametre=p, ancien_nom=renamed_from[0],
            ))
        elif mentioned:
            issues.append(issue(
                "parametre_non_mentionne", A_VERIFIER,
                f"La docstring cite d'autres paramètres mais pas « {p} ».",
                parametre=p,
            ))
    return issues


def compare_versions(old: CodeElement, new: CodeElement) -> list[Issue]:
    """Mode incrémental : la signature a changé entre deux commits, mais pas la docstring."""
    if old.params == new.params or old.docstring.strip() != new.docstring.strip() or not new.has_docstring:
        return []
    added = [p for p in new.params if p not in old.params]
    removed = [p for p in old.params if p not in new.params]
    parts = []
    if added:
        parts.append("ajouté(s) : " + ", ".join(added))
    if removed:
        parts.append("supprimé(s) : " + ", ".join(removed))
    return [Issue(
        new.key, new.qualname, new.file, new.lineno,
        "signature_modifiee", ECART,
        "La signature a changé depuis le commit de référence mais la docstring est restée la même ("
        + " ; ".join(parts or ["ordre des paramètres modifié"]) + ").",
        {"ajoutes": added, "supprimes": removed},
    )]


def check_project(elements: list[CodeElement], previous: dict[str, CodeElement] | None = None) -> list[Issue]:
    """Tous les écarts du projet. `previous` : éléments du commit de référence, indexés par clé."""
    issues: list[Issue] = []
    for el in elements:
        found = check_element(el)
        if previous and el.key in previous:
            history = compare_versions(previous[el.key], el)
            if history:
                # l'historique est plus fiable : il remplace les déductions du texte
                found = [i for i in found if i.severity == MANQUANT] + history
        issues.extend(found)
    order = {ECART: 0, A_VERIFIER: 1, MANQUANT: 2}
    return sorted(issues, key=lambda i: (order[i.severity], i.file, i.lineno))


def summarize(issues: list[Issue]) -> dict:
    return {
        "ecarts": sum(i.severity == ECART for i in issues),
        "a_verifier": sum(i.severity == A_VERIFIER for i in issues),
        "docstrings_manquantes": sum(i.severity == MANQUANT for i in issues),
    }
