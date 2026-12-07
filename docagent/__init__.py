"""DocAgent : agent de documentation automatique pour projets Python.

Modules principaux :
- analysis  : analyse statique du code (module ast, le code n'est jamais exécuté)
- drift     : détection des écarts entre le code et sa documentation
- docgen    : génération de docstrings avec notre modèle CodeT5 fine-tuné
- rag       : indexation du projet et questions-réponses (RAG)
- patcher   : application des docstrings acceptées et génération d'un patch
- agent     : orchestration des étapes avec LangGraph
"""

__version__ = "0.1.0"
