"""Tests des modules sans modèle : analyse, écarts, docstrings, patch, RAG."""

import ast
import textwrap

import pytest
from conftest import DEMO

from docagent.analysis import analyze_project, extract_elements
from docagent.docgen import build_docstring, template_summary, validate_docstring
from docagent.drift import ECART, check_element, compare_versions, documented_params
from docagent.patcher import apply_docstring, make_patch
from docagent.rag import CodeIndex, Embedder
from docagent.textproc import clean_summary, normalize_code, split_identifier, strip_docstring


def elements_of(code: str):
    return {e.qualname: e for e in extract_elements(textwrap.dedent(code), "m.py")}


# ------------------------------- textproc --------------------------------- #

def test_strip_docstring_and_normalize():
    code = 'def f(a):\n    """Doc."""\n    # commentaire\n    return a\n'
    assert '"""' not in strip_docstring(code)
    assert normalize_code(code) == "def f(a): return a"


def test_strip_docstring_python2_fallback():
    code = 'def f(a):\n    """Doc."""\n    print a\n'
    assert "Doc" not in strip_docstring(code)


def test_clean_summary_keeps_first_paragraph():
    doc = "Compute fees.\n\n:param x: amount\n"
    assert clean_summary(doc) == "Compute fees."
    assert clean_summary("Line one\ncontinues.\nArgs:\n  x: y") == "Line one continues."


def test_split_identifier():
    assert split_identifier("calculerFrais") == "calculer frais"
    assert split_identifier("calculer_frais") == "calculer frais"


# ------------------------------- analysis --------------------------------- #

def test_analyze_demo_project():
    a = analyze_project(DEMO)
    st = a.stats()
    assert st["fichiers"] == 5 and st["classes"] == 4 and st["fichiers_en_erreur"] == 0
    withdraw = a.element("bank/accounts.py::Account.withdraw")
    assert withdraw.params == ["amount", "reason"]          # self ignoré
    assert "bank.fees" in a.imports["bank.transfers"]


def test_cls_is_kept_for_plain_functions():
    els = elements_of("""
        def command(name, cls=None):
            pass
        class A:
            @classmethod
            def make(cls, x):
                pass
            @staticmethod
            def util(cls):
                pass
    """)
    assert els["command"].params == ["name", "cls"]
    assert els["A.make"].params == ["x"]
    assert els["A.util"].params == ["cls"]


def test_syntax_error_is_reported(tmp_path):
    (tmp_path / "ok.py").write_text("def f():\n    pass\n")
    (tmp_path / "ko.py").write_text("def f(:\n")
    a = analyze_project(tmp_path)
    assert a.files == ["ok.py"] and a.errors[0]["fichier"] == "ko.py"


# --------------------------------- drift ---------------------------------- #

def test_documented_params_three_styles():
    google = "Résumé.\n\nArgs:\n    a (int): x.\n    b: y.\n\nReturns:\n    z"
    rest = "Résumé.\n\n:param a: x\n:param int b: y\n"
    numpy = "Résumé.\n\nParameters\n----------\na : int\n    x\nb, c : str\n    y\n\nReturns\n-------\nint"
    assert documented_params(google) == {"a", "b"}
    assert documented_params(rest) == {"a", "b"}
    assert documented_params(numpy) == {"a", "b", "c"}
    assert documented_params("Pas de section.") is None


def test_drift_on_demo():
    a = analyze_project(DEMO)
    issues = {(i.qualname, i.type) for el in a.elements for i in check_element(el)}
    assert ("Account.withdraw", "parametre_non_documente") in issues
    assert ("apply_discount", "parametre_inexistant") in issues
    assert ("open_account", "parametre_inexistant") in issues
    assert ("convert_currency", "docstring_manquante") in issues
    assert not any(q == "Account.deposit" for q, _ in issues)


def test_kwargs_documented_options_are_not_errors():
    el = elements_of('''
        def run(path, **options):
            """Run.

            Args:
                path: file.
                verbose: passed through options.
            """
    ''')["run"]
    assert check_element(el) == []


def test_renamed_parameter_detected_without_section():
    el = elements_of('''
        def encode(stream_v2):
            """Return the encoding of ``stream``."""
    ''')["encode"]
    assert [i.type for i in check_element(el)] == ["parametre_renomme_probable"]


def test_compare_versions_incremental_mode():
    old = elements_of('def f(a):\n    """Use a."""\n')["f"]
    new = elements_of('def f(a, b):\n    """Use a."""\n')["f"]
    issues = compare_versions(old, new)
    assert issues and issues[0].severity == ECART and issues[0].detail["ajoutes"] == ["b"]
    assert compare_versions(old, old) == []


# --------------------------------- docgen --------------------------------- #

def test_build_docstring_uses_real_signature():
    el = elements_of("def calculer(montant: float, pays: str = 'MA') -> float:\n    return 1\n")["calculer"]
    doc = build_docstring(el, "calcule les frais")
    assert doc.startswith("Calcule les frais.")
    assert documented_params(doc) == {"montant", "pays"}
    assert "montant (float)" in doc and "Returns:" in doc
    assert validate_docstring(el, doc, "Calcule les frais du virement") == []


def test_build_docstring_keeps_existing_descriptions():
    el = elements_of('''
        def f(a, b):
            """Old.

            Args:
                a: description gardée.
            """
    ''')["f"]
    doc = build_docstring(el, "Nouveau résumé", el.docstring)
    assert "a: description gardée." in doc and "b: TODO: describe." in doc


def test_validate_detects_invented_parameters():
    el = elements_of("def f(a):\n    pass\n")["f"]
    problems = validate_docstring(el, "Résumé.\n\nArgs:\n    a: x\n    z: y", "Fait quelque chose ici")
    assert any("inventés" in p for p in problems)


def test_template_summary():
    el = elements_of("def calculer_frais(x):\n    pass\n")["calculer_frais"]
    assert template_summary(el) == "Calculer frais."


# --------------------------------- patch ---------------------------------- #

def test_apply_docstring_insert_and_replace():
    src = textwrap.dedent('''
        class A:
            def f(self, x):
                return x

            def g(self):
                """Ancienne."""
                return 1
    ''')
    out = apply_docstring(src, "A.f", "Renvoie x.\n\nArgs:\n    x: valeur.")
    out = apply_docstring(out, "A.g", "Nouvelle.")
    tree = ast.parse(out)
    cls = tree.body[0]
    assert ast.get_docstring(cls.body[0]).startswith("Renvoie x.")
    assert ast.get_docstring(cls.body[1]) == "Nouvelle."


def test_make_patch_rejects_path_traversal(tmp_path):
    (tmp_path / "m.py").write_text("def f():\n    return 1\n")
    res = make_patch(tmp_path, [{"file": "../m.py", "qualname": "f", "docstring": "x"},
                                {"file": "m.py", "qualname": "f", "docstring": "Fait f."}])
    assert res["fichiers"] == ["m.py"] and "+++ b/m.py" in res["patch"]
    assert res["erreurs"][0]["erreur"] == "chemin hors du projet"


# ---------------------------------- RAG ----------------------------------- #

@pytest.fixture(scope="module")
def index(tmp_path_factory):
    a = analyze_project(DEMO)
    idx = CodeIndex("test-demo", Embedder(allow_download=False), tmp_path_factory.mktemp("chroma"))
    idx.add(a.elements)
    return idx


def test_rag_finds_relevant_function(index):
    best, _ = index.search("compute the fee of a transfer", k=3)[0]
    assert best.qualname == "compute_fee"


def test_rag_finds_account_opening(index):
    names = [e.qualname for e, _ in index.search("open a new account", k=3)]
    assert "open_account" in names


def test_correction_keeps_developer_summary():
    """Docstring existante avec un écart : le résumé du développeur est gardé, seuls les paramètres changent."""
    from docagent.agent import DocAgent
    from tests.conftest import DEMO

    agent = DocAgent()
    ctx = agent.analyze("local", str(DEMO))
    prop = agent.propose_docstring(ctx.project_id, "bank/accounts.py::Account.withdraw")
    assert prop.source == "docstring"
    assert prop.docstring.startswith("Take money out of the account.")
    assert "amount (float): sum to withdraw." in prop.docstring
    assert "reason (str): TODO: describe." in prop.docstring
    assert "float: the new balance." in prop.docstring

    renamed = agent.propose_docstring(ctx.project_id, "bank/fees.py::apply_discount").docstring
    assert "premium_customer (bool): true if the customer has the premium plan." in renamed
    assert "is_premium_customer" not in renamed
