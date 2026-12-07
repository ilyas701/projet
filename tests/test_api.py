"""Tests de bout en bout de l'API (sans modèle entraîné : mode gabarit)."""

import io
import zipfile

import pytest
from conftest import DEMO
from fastapi.testclient import TestClient

from api.main import app


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


@pytest.fixture(scope="module")
def project(client):
    r = client.post("/analyze", json={"local_path": str(DEMO)})
    assert r.status_code == 200, r.text
    return r.json()


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["modele"]["mode"] == "gabarit"


def test_analyze_summary(project):
    assert project["stats"]["fichiers"] == 5
    assert project["ecarts"]["ecarts"] >= 4
    assert project["indexe"] is True
    assert project["architecture_mermaid"].startswith("flowchart")
    assert any("Index RAG" in line for line in project["journal"])


def test_issues_and_elements(client, project):
    pid = project["project_id"]
    issues = client.get(f"/projects/{pid}/issues").json()
    assert issues[0]["severity"] == "ecart"           # les écarts réels en premier
    missing = client.get(f"/projects/{pid}/elements", params={"missing_only": True}).json()
    assert {"convertir_devise", "verifier_plafond"} <= {e["qualname"] for e in missing}


def test_docstring_then_patch(client, project):
    pid = project["project_id"]
    prop = client.post(f"/projects/{pid}/docstring", json={"key": "banque/frais.py::convertir_devise"}).json()
    assert prop["source"] == "gabarit"
    assert "montant" in prop["docstring"] and "taux_change" in prop["docstring"]
    patch = client.post(f"/projects/{pid}/patch", json={"items": [
        {"file": prop["file"], "qualname": prop["qualname"], "docstring": prop["docstring"]}
    ]}).json()
    assert patch["fichiers"] == ["banque/frais.py"]
    assert '+    """Convertir devise.' in patch["patch"]


def test_ask(client, project):
    res = client.post(f"/projects/{project['project_id']}/ask",
                      json={"question": "Où sont calculés les frais d'un virement ?"}).json()
    assert res["resultats"][0]["qualname"] == "calculer_frais"
    assert "calculer_frais" in res["reponse"]


def test_upload_zip(client):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for path in DEMO.rglob("*.py"):
            zf.write(path, f"banque_demo/{path.relative_to(DEMO).as_posix()}")
    r = client.post("/analyze/upload", files={"file": ("demo.zip", buf.getvalue(), "application/zip")})
    assert r.status_code == 200, r.text
    assert r.json()["stats"]["fichiers"] == 5


def test_zip_slip_is_rejected(client):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../../evil.py", "x = 1")
    r = client.post("/analyze/upload", files={"file": ("evil.zip", buf.getvalue(), "application/zip")})
    assert r.status_code == 400 and "dangereux" in r.json()["detail"]


@pytest.mark.parametrize("url", ["file:///etc", "git@github.com:a/b.git", "ext::sh -c id", "https://x/--upload-pack=id"])
def test_bad_git_urls_are_rejected(client, url):
    assert client.post("/analyze", json={"repo_url": url}).status_code == 400


def test_demo_endpoint(client):
    body = client.post("/analyze/demo").json()
    assert body["source"].startswith("projet de démonstration") and body["stats"]["fichiers"] == 5


def test_unknown_project(client):
    assert client.get("/projects/inconnu").status_code == 404
