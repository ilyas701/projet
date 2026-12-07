"""Interface web de DocAgent (Streamlit).

L'interface ne contient aucune logique d'IA : elle appelle l'API FastAPI.
Lancer : streamlit run ui/app.py   (l'API doit tourner sur DOCAGENT_API_URL)
"""

from __future__ import annotations

import html
import os

import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components

API_URL = os.getenv("DOCAGENT_API_URL", "http://localhost:8000").rstrip("/")
TIMEOUT = 600

st.set_page_config(page_title="DocAgent", page_icon="📘", layout="wide")

SEVERITE = {"ecart": "🔴 Écart", "a_verifier": "🟡 À vérifier", "manquant": "🟠 Manquant"}
SOURCE = {"modele": "notre modèle CodeT5", "gabarit": "gabarit (modèle non entraîné)", "docstring": "docstring existante"}


# --------------------------------------------------------------------------- #
# Appels à l'API
# --------------------------------------------------------------------------- #

def api(method: str, path: str, **kwargs):
    try:
        r = requests.request(method, f"{API_URL}{path}", timeout=TIMEOUT, **kwargs)
    except requests.RequestException:
        st.error(f"API injoignable à l'adresse {API_URL}. Lancez-la avec : uvicorn api.main:app")
        st.stop()
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        st.error(f"Erreur {r.status_code} : {detail}")
        return None
    return r.json()


def state():
    s = st.session_state
    s.setdefault("project", None)
    s.setdefault("proposals", {})
    s.setdefault("accepted", {})
    s.setdefault("chat", [])
    return s


S = state()


def reset_project(summary: dict) -> None:
    S.project = summary
    S.proposals, S.accepted, S.chat = {}, {}, []
    S.elements = api("GET", f"/projects/{summary['project_id']}/elements") or []
    S.issues = api("GET", f"/projects/{summary['project_id']}/issues") or []


# --------------------------------------------------------------------------- #
# Barre latérale
# --------------------------------------------------------------------------- #

with st.sidebar:
    st.title("📘 DocAgent")
    st.caption("Documentation automatique de projets Python")

    mode = st.radio("Source du projet", ["Dépôt GitHub", "Archive .zip", "Démo banque"], horizontal=True)
    url, upload = None, None
    if mode == "Dépôt GitHub":
        url = st.text_input("URL du dépôt", placeholder="https://github.com/utilisateur/projet")
    elif mode == "Archive .zip":
        upload = st.file_uploader("Archive du projet", type=["zip"])
    else:
        st.caption("Petit projet bancaire fictif avec des docstrings manquantes et des écarts volontaires.")
    with st.expander("Mode incrémental"):
        base_ref = st.text_input(
            "Commit de référence", placeholder="HEAD~1",
            help="Compare avec une version précédente pour détecter les signatures modifiées "
                 "dont la docstring n'a pas suivi.",
        )

    if st.button("Analyser le projet", type="primary", use_container_width=True):
        with st.spinner("Analyse, détection des écarts et indexation RAG..."):
            if mode == "Démo banque":
                res = api("POST", "/analyze/demo")
            elif url:
                res = api("POST", "/analyze", json={"repo_url": url, "base_ref": base_ref or None})
            elif upload is not None:
                res = api("POST", "/analyze/upload", files={"file": (upload.name, upload.getvalue(), "application/zip")})
            else:
                st.warning("Donnez une URL ou une archive .zip.")
                res = None
        if res:
            reset_project(res)

    if S.project:
        st.divider()
        stats, ecarts = S.project["stats"], S.project["ecarts"]
        c1, c2 = st.columns(2)
        c1.metric("Fichiers", stats["fichiers"])
        c2.metric("Fonctions", stats["fonctions_et_methodes"])
        c1.metric("Couverture", f"{stats['couverture']} %")
        c2.metric("Écarts", ecarts["ecarts"])

    st.divider()
    health = api("GET", "/health")
    if health:
        m = health["modele"]
        if m["charge"]:
            st.success("Modèle : CodeT5 fine-tuné chargé")
        else:
            st.warning("Modèle non entraîné : mode gabarit")
        st.caption(f"Embeddings : {health['embeddings']}")


# --------------------------------------------------------------------------- #
# Page principale
# --------------------------------------------------------------------------- #

st.header("Agent de documentation automatique")

if not S.project:
    st.info(
        "1. Donnez l'URL d'un dépôt GitHub public ou une archive .zip dans la barre latérale.\n"
        "2. Cliquez sur **Analyser le projet**.\n"
        "3. Générez les docstrings, corrigez les écarts ou posez des questions sur le code."
    )
    st.stop()

pid = S.project["project_id"]
st.caption(f"Projet analysé : {S.project['source']}")
with st.expander("Journal de l'agent"):
    st.code("\n".join(S.project["journal"]), language="text")

ELEMENTS = {e["key"]: e for e in S.elements}


def render_proposal(key: str, area_key: str) -> None:
    """Affiche le code, la docstring proposée et les boutons de validation."""
    el = ELEMENTS[key]
    left, right = st.columns(2)
    with left:
        st.markdown(f"**Code** — `{el['file']}`, ligne {el['lineno']}")
        st.code(el["source"], language="python")
    with right:
        if st.button("Générer la docstring", key=f"gen_{area_key}", type="primary"):
            with st.spinner("Génération..."):
                prop = api("POST", f"/projects/{pid}/docstring", json={"key": key})
            if prop:
                S.proposals[key] = prop
        prop = S.proposals.get(key)
        if prop:
            conf = f" · confiance {prop['confidence']:.0%}" if prop["confidence"] is not None else ""
            st.markdown(f"**Docstring proposée** ({SOURCE.get(prop['source'], prop['source'])}{conf})")
            text = st.text_area("Modifiable avant acceptation", prop["docstring"], height=220, key=f"ta_{area_key}")
            for pb in prop["problems"]:
                st.warning(pb)
            a, b = st.columns(2)
            if a.button("✓ Accepter", key=f"ok_{area_key}", use_container_width=True):
                S.accepted[key] = {"file": el["file"], "qualname": el["qualname"], "docstring": text}
                st.success("Acceptée : elle sera incluse dans le patch.")
            if b.button("✗ Rejeter", key=f"ko_{area_key}", use_container_width=True):
                S.proposals.pop(key, None)
                S.accepted.pop(key, None)
                st.rerun()
        elif el["docstring"]:
            st.markdown("**Docstring actuelle**")
            st.code(el["docstring"], language="text")


tab_doc, tab_ecarts, tab_qa, tab_archi = st.tabs(
    ["📝 Docstrings", "⚠️ Écarts", "💬 Questions sur le code", "🏗️ Architecture"]
)

# ------------------------------ Docstrings -------------------------------- #
with tab_doc:
    missing = [e for e in S.elements if not e["has_docstring"]]
    st.subheader(f"{len(missing)} éléments sans docstring")
    if missing:
        labels = {e["key"]: f"{e['qualname']}  —  {e['file']}" for e in missing}
        key = st.selectbox("Élément", list(labels), format_func=labels.get)
        render_proposal(key, "doc")

        if st.button(f"Générer pour tous ({min(len(missing), 30)} max)"):
            bar = st.progress(0.0)
            for i, e in enumerate(missing[:30]):
                prop = api("POST", f"/projects/{pid}/docstring", json={"key": e["key"]})
                if prop:
                    S.proposals[e["key"]] = prop
                bar.progress((i + 1) / min(len(missing), 30))
            st.success("Propositions générées : sélectionnez un élément pour les relire.")

    st.divider()
    st.subheader(f"Patch ({len(S.accepted)} docstrings acceptées)")
    st.caption("Rien n'est modifié dans votre dépôt : téléchargez le patch, relisez-le, puis appliquez-le avec `git apply docagent.patch`.")
    if S.accepted and st.button("Construire le patch"):
        res = api("POST", f"/projects/{pid}/patch", json={"items": list(S.accepted.values())})
        if res:
            for err in res["erreurs"]:
                st.warning(f"{err['fichier']} : {err.get('element', '')} — {err['erreur']}")
            if res["patch"]:
                st.code(res["patch"], language="diff")
                st.download_button("Télécharger docagent.patch", res["patch"], file_name="docagent.patch")

# -------------------------------- Écarts ---------------------------------- #
with tab_ecarts:
    issues = S.issues
    if not issues:
        st.success("Aucun écart détecté.")
    else:
        sev = st.multiselect("Gravité", list(SEVERITE), default=["ecart", "a_verifier"], format_func=SEVERITE.get)
        rows = [i for i in issues if i["severity"] in sev]
        df = pd.DataFrame([{
            "Gravité": SEVERITE[i["severity"]], "Élément": i["qualname"], "Fichier": i["file"],
            "Ligne": i["lineno"], "Problème": i["message"],
        } for i in rows])
        st.dataframe(df, use_container_width=True, hide_index=True)
        keys = list(dict.fromkeys(i["key"] for i in rows if i["key"] in ELEMENTS))
        if keys:
            st.subheader("Corriger un élément")
            key = st.selectbox("Élément à corriger", keys, format_func=lambda k: ELEMENTS[k]["qualname"])
            render_proposal(key, "ecart")

# ------------------------------- Questions -------------------------------- #
with tab_qa:
    st.caption("Exemples : « Où sont calculés les frais ? », « Comment ouvrir un compte ? »")
    for msg in S.chat:
        with st.chat_message(msg["role"]):
            st.markdown(msg["text"])
            for h in msg.get("hits", []):
                with st.expander(f"{h['qualname']} — {h['file']}:{h['lineno']} (score {h['score']})"):
                    st.markdown(f"*{h['summary']}* — source : {SOURCE.get(h['summary_source'], h['summary_source'])}")
                    st.code(h["source"], language="python")
    question = st.chat_input("Posez une question sur le code...")
    if question:
        S.chat.append({"role": "user", "text": question})
        res = api("POST", f"/projects/{pid}/ask", json={"question": question, "k": 5})
        if res:
            S.chat.append({"role": "assistant", "text": res["reponse"], "hits": res["resultats"]})
        st.rerun()

# ------------------------------ Architecture ------------------------------ #
with tab_archi:
    st.caption("Dépendances entre les modules du projet (imports internes).")
    mermaid = S.project["architecture_mermaid"]
    components.html(
        f"""<div class="mermaid">{html.escape(mermaid)}</div>
        <script type="module">
        import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
        mermaid.initialize({{ startOnLoad: true }});
        </script>""",
        height=500, scrolling=True,
    )
    with st.expander("Code Mermaid"):
        st.code(mermaid, language="text")
