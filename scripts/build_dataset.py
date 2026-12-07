"""Construit le dataset de l'agent de documentation automatique (projet 14).

Analyse statique (module ast, aucun code n'est exécuté) de 5 projets Python
open source, puis injection contrôlée d'écarts code/documentation.
Usage : python -I build_dataset.py <dossier_sources> <sortie.csv>
"""
import ast
import copy
import csv
import random
import re
import sys
from pathlib import Path

PROJETS = {
    "requests": ("requests", "2.32.3", "Apache-2.0"),
    "flask": ("flask", "3.0.3", "BSD-3-Clause"),
    "click": ("click", "8.1.7", "BSD-3-Clause"),
    "fastapi": ("fastapi", "0.115.0", "MIT"),
    "httpx": ("httpx", "0.27.2", "BSD-3-Clause"),
}
TAUX_ECART = 0.15
random.seed(42)


def params_de(node):
    a = node.args
    noms = [x.arg for x in a.posonlyargs + a.args + a.kwonlyargs]
    if a.vararg:
        noms.append(a.vararg.arg)
    if a.kwarg:
        noms.append(a.kwarg.arg)
    return [n for n in noms if n not in ("self", "cls")]


def signature(node):
    if isinstance(node, ast.ClassDef):
        bases = ", ".join(ast.unparse(b) for b in node.bases)
        return f"class {node.name}({bases})" if bases else f"class {node.name}"
    pre = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return f"{pre} {node.name}({ast.unparse(node.args)}){ret}"


def ratio_params_doc(params, doc):
    if not params:
        return ""
    if not doc:
        return 0.0
    vus = sum(1 for p in params if re.search(rf"\b{re.escape(p)}\b", doc))
    return round(vus / len(params), 2)


def injecter_ecart(node, doc):
    """Modifie la signature sans toucher la docstring. Renvoie (node, type) ou None."""
    params = params_de(node)
    doc_cites = [p for p in params if re.search(rf"\b{re.escape(p)}\b", doc)]
    choix = ["parametre_ajoute"]
    if doc_cites:
        choix += ["parametre_renomme", "parametre_supprime"]
    t = random.choice(choix)
    n = copy.deepcopy(node)
    a = n.args
    if t == "parametre_ajoute":
        a.kwonlyargs.append(ast.arg(arg="timeout_s", annotation=ast.Name("float")))
        a.kw_defaults.append(ast.Constant(30.0))
        return n, t
    cible = random.choice(doc_cites)
    for lst in (a.posonlyargs, a.args, a.kwonlyargs):
        for i, x in enumerate(lst):
            if x.arg != cible:
                continue
            if t == "parametre_renomme":
                x.arg = cible + "_v2"
                return n, t
            # suppression : retirer aussi le défaut correspondant
            if lst is a.kwonlyargs:
                del a.kw_defaults[i]
            elif lst is a.args:
                nd = len(a.defaults)
                idx_def = i - (len(a.args) - nd)
                if idx_def >= 0:
                    del a.defaults[idx_def]
                elif nd:  # un param sans défaut avant des params avec défaut : ok
                    pass
            del lst[i]
            try:
                ast.unparse(n)
            except Exception:
                return None
            return n, t
    for spec in ("vararg", "kwarg"):
        v = getattr(a, spec)
        if v and v.arg == cible:
            if t == "parametre_renomme":
                v.arg = cible + "_v2"
            else:
                setattr(a, spec, None)
            return n, t
    return None


def parcourir(tree, src):
    """Renvoie (node, nom_qualifié, type) pour fonctions, méthodes et classes."""
    out = []

    def visit(node, prefixe, dans_classe):
        for enfant in ast.iter_child_nodes(node):
            if isinstance(enfant, ast.ClassDef):
                q = prefixe + enfant.name
                out.append((enfant, q, "classe"))
                visit(enfant, q + ".", True)
            elif isinstance(enfant, (ast.FunctionDef, ast.AsyncFunctionDef)):
                q = prefixe + enfant.name
                out.append((enfant, q, "methode" if dans_classe else "fonction"))
                # fonctions imbriquées ignorées (détails d'implémentation)

    visit(tree, "", False)
    return out


def main(racine, sortie):
    racine = Path(racine)
    lignes = []
    for dossier in sorted(racine.iterdir()):
        cle = dossier.name.split("-")[0].lower()
        if cle not in PROJETS:
            continue
        pkg, version, licence = PROJETS[cle]
        for f in sorted((dossier / pkg).rglob("*.py")):
            src = f.read_text(encoding="utf-8")
            tree = ast.parse(src)
            rel = f.relative_to(dossier).as_posix()
            for node, qual, typ in parcourir(tree, src):
                doc = ast.get_docstring(node) or ""
                params = params_de(node) if typ != "classe" else []
                code = ast.get_source_segment(src, node) or ""
                sig = signature(node)
                base = {
                    "projet": cle,
                    "version": version,
                    "licence": licence,
                    "fichier": rel,
                    "nom_qualifie": qual,
                    "type_element": typ,
                    "est_public": int(not node.name.startswith("_")),
                    "decorateurs": "|".join(ast.unparse(d) for d in node.decorator_list),
                    "ligne_debut": node.lineno,
                    "ligne_fin": node.end_lineno,
                    "nb_lignes": node.end_lineno - node.lineno + 1,
                    "nb_parametres": len(params) if typ != "classe" else "",
                    "annotation_retour": ast.unparse(node.returns)
                    if typ != "classe" and node.returns else "",
                    "signature_originale": sig,
                    "signature_courante": sig,
                    "code": code,
                    "docstring_reference": doc,
                    "a_docstring": int(bool(doc)),
                    "nb_mots_docstring": len(doc.split()),
                    "ratio_params_documentes": ratio_params_doc(params, doc),
                    "ecart_injecte": 0,
                    "type_ecart": "aucun",
                }
                lignes.append(base)
                # écart simulé : uniquement sur fonctions/méthodes documentées
                if typ != "classe" and doc and random.random() < TAUX_ECART:
                    r = injecter_ecart(node, doc)
                    if r:
                        n2, t = r
                        row = dict(base)
                        row["signature_courante"] = signature(n2)
                        row["code"] = ast.unparse(n2)
                        row["ecart_injecte"] = 1
                        row["type_ecart"] = t
                        row["ratio_params_documentes"] = ratio_params_doc(params_de(n2), doc)
                        row["nb_parametres"] = len(params_de(n2))
                        lignes.append(row)
    for i, r in enumerate(lignes, 1):
        r["id"] = f"DOC-{i:05d}"
    champs = ["id"] + [k for k in lignes[0] if k != "id"]
    with open(sortie, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=champs, quoting=csv.QUOTE_MINIMAL)
        w.writeheader()
        w.writerows(lignes)
    print(f"{len(lignes)} lignes, {len(champs)} colonnes -> {sortie}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
