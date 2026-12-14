# DocAgent – Agent de documentation automatique

> Projet n°14 · Cours *Développement et déploiement d'applications intelligentes* · EMSI Casablanca
> **Binôme (G2)** : Ilyas Errifay · Othman Raji

DocAgent analyse un projet **Python**, rédige les docstrings manquantes avec **notre propre modèle** (CodeT5-small fine-tuné), détecte les **écarts entre le code et la documentation** et répond aux **questions sur le code** grâce à un **RAG**.

---

## Sommaire

1. [Le problème](#le-problème)
2. [Fonctionnalités](#fonctionnalités)
3. [Architecture](#architecture)
4. [Notre modèle](#notre-modèle)
5. [Données](#données)
6. [Résultats](#résultats)
7. [Installation et lancement](#installation-et-lancement)
8. [Interface web](#interface-web)
9. [Entraîner le modèle sur Kaggle](#entraîner-le-modèle-sur-kaggle)
10. [API](#api)
11. [Tests et intégration continue](#tests-et-intégration-continue)
12. [Structure du dépôt](#structure-du-dépôt)
13. [Limites](#limites)

---

## Le problème

Dans la plupart des projets, la documentation du code est **absente** (on la remet à plus tard) ou **fausse** (le code change, la docstring reste). Les nouveaux développeurs perdent du temps à lire le code, et une documentation fausse provoque des erreurs.

Les outils existants (Sphinx, pdoc, mkdocstrings) **affichent** les docstrings déjà écrites : ils ne les rédigent pas, ne vérifient pas qu'elles correspondent au code et ne répondent pas aux questions.

## Fonctionnalités

| N° | Fonctionnalité | Ce que voit l'utilisateur | Technique |
| :-: | :---- | :---- | :---- |
| F1 | **Analyse et indexation** | Statistiques du projet, couverture de documentation, schéma des dépendances | `ast` (le code n'est jamais exécuté), ChromaDB |
| F2 | **Génération des docstrings** | Une docstring proposée par fonction, modifiable, avec un score de confiance | **Notre modèle CodeT5-small fine-tuné** + sections Args/Returns tirées de la vraie signature |
| F3 | **Détection des écarts** | Tableau des incohérences code / documentation, par gravité | Règles d'analyse (styles Google, reST, NumPy) + comparaison avec un commit précédent |
| F4 | **Questions sur le code (RAG)** | « Où sont calculés les frais ? » → fonction, fichier, ligne, résumé, code | Embeddings multilingues + ChromaDB + notre modèle pour résumer |
| F5 | **Patch de correction** | Fichier `docagent.patch` à relire et appliquer avec `git apply` | `difflib` ; rien n'est écrit dans le dépôt sans validation |

| Docstrings | Écarts | Questions (RAG) |
| :-: | :-: | :-: |
| ![Docstrings](docs/captures/docstrings.png) | ![Écarts](docs/captures/ecarts.png) | ![Questions](docs/captures/questions.png) |

**Pourquoi le modèle ne rédige que le résumé ?** Les sections `Args` et `Returns` sont construites à partir de la vraie signature : l'agent ne peut donc ni inventer ni oublier un paramètre. Une validation automatique vérifie chaque proposition et, si besoin, l'agent régénère (3 essais au maximum).

## Architecture

```mermaid
flowchart LR
    U["Développeur"] --> UI["Interface web<br/>(HTML, CSS, JavaScript)"]
    UI -->|HTTP| API["API FastAPI"]
    API --> AG["Agent LangGraph"]

    subgraph Analyse["Graphe d'analyse"]
        L["Charger<br/>(GitHub, .zip, démo)"] --> A["Analyser<br/>(ast)"] --> H["Historique<br/>(commit de référence)"] --> E["Détecter les écarts<br/>(règles)"] --> I["Indexer<br/>(RAG)"]
    end
    subgraph Doc["Graphe docstring"]
        G["Générer"] --> V["Valider"] -->|problème| G
    end
    subgraph QA["Graphe question"]
        R["Rechercher"] --> RE["Répondre"]
    end

    AG --> Analyse
    AG --> Doc
    AG --> QA
    G --> M["Notre modèle<br/>CodeT5-small fine-tuné"]
    RE --> M
    I --> C[("ChromaDB")]
    R --> C
    I --> EMB["Modèle d'embeddings<br/>multilingue"]
    R --> EMB
```

L'interface ne contient aucune logique d'IA : elle appelle l'API, qui délègue à l'agent. L'agent enchaîne ses étapes avec **LangGraph** (une bibliothèque qui décrit un agent comme un graphe d'étapes, avec des boucles comme *générer → valider → régénérer*).

## Notre modèle

| | |
| :---- | :---- |
| Modèle de départ | [`Salesforce/codet5-small`](https://huggingface.co/Salesforce/codet5-small) (≈ 60 M paramètres, pré-entraîné sur du code) |
| Méthode | **Fine-tuning** : on continue l'entraînement sur notre tâche (code Python → résumé de docstring) |
| Données | CodeXGLUE code-to-text, partie Python ([lien Hugging Face](https://huggingface.co/datasets/google/code_x_glue_ct_code_to_text)) |
| Prétraitement | docstring et commentaires retirés du code, premier paragraphe de la docstring comme cible, 3 à 48 mots |
| Protection contre la fuite de données | les projets de notre jeu de test (Flask, Click, HTTPX, FastAPI, requests) sont **exclus** de l'entraînement |
| Matériel | GPU gratuits de Kaggle (2 × T4) |
| Notebook | [`training/docagent_kaggle.ipynb`](training/docagent_kaggle.ipynb) |

Pourquoi pas un modèle entraîné depuis zéro ? Un modèle de langage depuis zéro demande des mois de calcul et des milliards d'exemples. Le fine-tuning nous donne un modèle spécialisé, à nous, avec les moyens d'un projet étudiant.

## Données

| Rôle | Données | Lien |
| :---- | :---- | :---- |
| **Entraînement** du modèle | CodeXGLUE code-to-text (Python), paires code → docstring issues de CodeSearchNet | [Hugging Face](https://huggingface.co/datasets/google/code_x_glue_ct_code_to_text) |
| **Test** de l'agent | Notre dataset : 2 108 fonctions, méthodes et classes de 5 bibliothèques Python, avec 103 écarts injectés volontairement | [`data/dataset_documentation_code.csv`](data/dataset_documentation_code.csv) |
| Échantillon (dossier de lancement) | 100 lignes du dataset de test | [`data/sample/dataset_echantillon.csv`](data/sample/dataset_echantillon.csv) |
| Démonstration | Petit projet bancaire fictif, en anglais, avec docstrings manquantes et écarts | [`examples/bank_demo/`](examples/bank_demo) |

Colonnes principales du dataset de test : `code`, `signature_originale`, `signature_courante`, `docstring_reference`, `ecart_injecte`, `type_ecart` (paramètre ajouté, renommé ou supprimé). Il est généré par [`scripts/build_dataset.py`](scripts/build_dataset.py).

Licences : CodeXGLUE est distribué sous licence C-UDA ; les projets de notre dataset de test sont sous Apache-2.0, BSD-3-Clause ou MIT.

## Résultats

### Détection des écarts (F3)

Mesurée sur les 847 fonctions documentées du dataset de test ([`training/evaluate_drift.py`](training/evaluate_drift.py)) :

| Mode | Précision | Rappel | F1 |
| :---- | :-: | :-: | :-: |
| **Incrémental** (comparaison avec la version précédente, comme `git diff`) | 1,00 | 1,00 | 1,00 |
| Instantané (version actuelle seule) | 0,61 | 0,26 | 0,37 |

Sans historique, beaucoup de docstrings ne citent pas leurs paramètres : un paramètre ajouté est alors indétectable avec certitude. **Le mode incrémental est donc le mode recommandé** (option « Commit de référence » dans l'interface). Le score parfait reste optimiste : nos écarts simulés portent sur la signature, pas sur le comportement des fonctions.

### Génération des docstrings (F2)

Mesurée sur 600 fonctions documentées du dataset de test, issues de projets exclus de l'entraînement ([`training/evaluate_model.py`](training/evaluate_model.py)). Le résumé généré est comparé au premier paragraphe de la vraie docstring.

| Méthode | ROUGE-L | BLEU-4 |
| :---- | :-: | :-: |
| Méthode de base (résumé tiré du nom de la fonction) | 17,41 | 2,80 |
| **Notre modèle CodeT5-small fine-tuné** | **29,81** | **12,74** |

Le fine-tuning apporte **+12,4 points de ROUGE-L** par rapport à la méthode de base (objectif : +10). Détail par projet (ROUGE-L) :

| requests | HTTPX | FastAPI | Click | Flask |
| :-: | :-: | :-: | :-: | :-: |
| 34,25 | 31,55 | 32,00 | 27,63 | 26,41 |

Entraînement : 100 000 exemples, 3 epochs, 2 × GPU T4 sur Kaggle.

## Installation et lancement

### Avec Docker (recommandé)

```bash
docker compose up --build
```

- **Interface web : http://localhost:8000** (servie par l'API)
- API et documentation Swagger : http://localhost:8000/docs
- Ancienne interface Streamlit, gardée pour comparaison : http://localhost:8501

### Sans Docker

```bash
python -m venv .venv && source .venv/bin/activate       # Windows : .venv\Scripts\activate
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt -r requirements-ui.txt

uvicorn api.main:app --reload
```

Ouvrez ensuite **http://localhost:8000** : l'API sert directement l'interface web, il n'y a rien d'autre à lancer. Choisissez **« Projet de démonstration »** puis **Analyser le projet** pour une démonstration immédiate.

## Interface web

L'interface (dossier `frontend/`) est écrite en HTML, CSS et JavaScript, sans framework ni étape de compilation. Les polices sont incluses dans le dépôt, l'interface marche donc sans connexion Internet.

Son idée : **DocAgent corrige la documentation comme un professeur corrige une copie**. Le code est affiché sur une feuille à grands carreaux ; les erreurs sont raturées et annotées au stylo rouge dans la marge, les propositions de l'agent sont écrites en vert.

| Vue | Ce qu'elle montre |
|---|---|
| Note | Taux de documentation entouré au stylo rouge, avec une appréciation (« Peut mieux faire. ») et le nombre d'écarts |
| La copie | Chaque fonction, sa signature et sa docstring ; les paramètres faux sont raturés et corrigés, une remarque est écrite dans la marge. Un bouton demande une docstring à notre modèle (avec son score de confiance), modifiable avant de l'ajouter au patch |
| Écarts | Tous les problèmes, classés par gravité ; un clic ouvre la fonction dans la copie |
| Questions | Questions en français sur le code (RAG) : fonction, fichier, ligne, résumé et code |
| Architecture | Graphe « qui importe qui », dessiné à la main |
| Patch | Différences en couleur, téléchargement de `docagent.patch` et commande `git apply` |

L'interface s'adapte au téléphone, se pilote au clavier et respecte le réglage « réduire les animations » du système.

Sans modèle entraîné, l'application fonctionne en **mode gabarit** (résumé tiré du nom de la fonction) ; la barre latérale l'indique. Au premier lancement, le modèle d'embeddings (quelques centaines de Mo) est téléchargé depuis Hugging Face.

## Entraîner le modèle sur Kaggle

1. Sur [kaggle.com](https://www.kaggle.com/code) : **New Notebook → File → Import Notebook** → choisir `training/docagent_kaggle.ipynb`.
2. **Settings → Accelerator → GPU T4 x2** et **Internet → On**.
3. **Save Version → Save & Run All** (l'entraînement continue même si la page est fermée).
4. Dans l'onglet **Output**, télécharger `docagent-codet5.zip` et le décompresser dans `models/docagent-codet5/`.
5. Relancer l'API : la barre latérale affiche « Modèle : CodeT5 fine-tuné chargé ».

Le notebook fait un test rapide sur 2 000 exemples et affiche une estimation de la durée totale avant l'entraînement complet (100 000 exemples × 3 epochs par défaut).

## API

| Méthode | Route | Rôle |
| :---- | :---- | :---- |
| GET | `/health` | État de l'API, du modèle et des embeddings |
| POST | `/analyze` | Analyse un dépôt GitHub public (`repo_url`, `base_ref` optionnel) |
| POST | `/analyze/upload` | Analyse une archive `.zip` |
| POST | `/analyze/demo` | Analyse le projet bancaire de démonstration |
| GET | `/projects/{id}` | Résumé : statistiques, écarts, journal de l'agent, schéma |
| GET | `/projects/{id}/elements` | Fonctions et classes (`missing_only=true` : sans docstring) |
| GET | `/projects/{id}/issues` | Écarts détectés |
| POST | `/projects/{id}/docstring` | Propose une docstring pour un élément (`key`) |
| POST | `/projects/{id}/ask` | Question sur le code (RAG) |
| POST | `/projects/{id}/patch` | Construit le patch des docstrings acceptées |

## Tests et intégration continue

```bash
pip install -r requirements-ci.txt
pytest -q                 # 35 tests
ruff check .
```

Les tests couvrent l'analyse, les règles d'écarts (trois styles de docstrings), la génération, le patch, le RAG, l'API de bout en bout (y compris les archives malveillantes et les URL dangereuses) et la chaîne d'entraînement avec un mini-modèle. GitHub Actions lance le lint, les tests, l'évaluation des écarts et la construction des images Docker à chaque push.

## Structure du dépôt

```
projet/
├── docagent/                 # cœur de l'agent
│   ├── analysis.py           #   F1 analyse statique (ast)
│   ├── drift.py              #   F3 détection des écarts
│   ├── docgen.py             #   F2 génération + validation des docstrings
│   ├── rag.py                #   F4 embeddings, ChromaDB, réponses
│   ├── patcher.py            #   F5 patch
│   ├── agent.py              #   orchestration LangGraph
│   ├── repo_loader.py        #   clonage Git, archives .zip
│   ├── textproc.py           #   prétraitement partagé entraînement / inférence
│   └── config.py
├── api/main.py               # API FastAPI
├── frontend/                 # interface web (HTML, CSS, JS, polices)
├── ui/app.py                 # ancienne interface Streamlit
├── training/                 # notre modèle
│   ├── docagent_kaggle.ipynb #   notebook Kaggle prêt à lancer
│   ├── prepare_data.py
│   ├── train_codet5.py
│   ├── evaluate_model.py
│   └── evaluate_drift.py
├── data/                     # dataset de test + échantillon
├── examples/bank_demo/       # projet de démonstration (en anglais)
├── models/                   # modèle entraîné (non versionné)
├── tests/                    # 35 tests pytest
├── docker/ , docker-compose.yml
└── .github/workflows/ci.yml
```

## Limites

- **Python uniquement** : choix assumé pour livrer un MVP complet en 4 semaines. L'architecture permet d'ajouter d'autres langages (par exemple avec tree-sitter).
- Le modèle rédige un **résumé d'une phrase, en anglais** (comme ses données d'entraînement et la convention des projets Python) ; les descriptions de chaque paramètre sont marquées « TODO: describe. », ou reprises de l'ancienne docstring.
- Les réponses du RAG désignent la bonne fonction et la résument ; ce n'est pas un chatbot conversationnel.
- Le code analysé n'est jamais exécuté, et les dépôts sont limités aux URL `https://` publiques.

## Crédits

Modèle de départ : CodeT5-small (Salesforce, licence Apache-2.0). Données d'entraînement : CodeXGLUE / CodeSearchNet. Projets du dataset de test : [requests](https://github.com/psf/requests), [Flask](https://github.com/pallets/flask), [Click](https://github.com/pallets/click), [HTTPX](https://github.com/encode/httpx), [FastAPI](https://github.com/fastapi/fastapi).
