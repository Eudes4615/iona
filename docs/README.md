# IONA — guide de démarrage

IONA est un assistant local en ligne de commande pour le pré-dimensionnement et l’analyse documentaire en génie civil. Il combine des calculateurs déterministes, un routeur de demandes, une mémoire de session, un moteur RAG local et une conversation avec Ollama.

> Les résultats sont une aide au pré-dimensionnement et à l’exploration documentaire. Ils ne remplacent pas la validation, les plans d’exécution ni la responsabilité d’un ingénieur qualifié.

## Installation

IONA cible Python 3.10 ou une version plus récente. Depuis la racine du dépôt :

```bash
python -m venv .venv
source .venv/bin/activate          # Linux/macOS
# .venv\Scripts\activate         # Windows PowerShell
python -m pip install -r requirements.txt
```

Le mode conversationnel et l’indexation RAG nécessitent un serveur Ollama local. Installer ensuite les modèles configurés, au minimum le modèle conversationnel préféré et le modèle d’embeddings :

```bash
ollama serve
ollama pull llama3.2
ollama pull nomic-embed-text
```

Les modèles réellement utilisés sont définis dans `config/config.yaml`. Si `llama3.2` n’est pas disponible, IONA essaie les modèles de secours configurés dans `modules/conversation.py`.

## Lancement

Depuis la racine du dépôt :

```bash
python iona.py
```

Le programme propose une boucle interactive. Les commandes principales sont les suivantes :

| Commande | Fonction |
|---|---|
| `!calcul ...` | Force le routage vers les calculateurs structurels. |
| `!rag ...` | Force une recherche dans les documents indexés. |
| `!projet` | Lance le chaînage dalle → poutre → poteau → semelle à partir d’un projet JSON. |
| `!rapport` | Génère un rapport de projet. |
| `!index <dossier>` | Indexe des fichiers PDF, DOCX, TXT ou Markdown. |
| `!liste` / `!stats` | Affiche les documents du magasin RAG et ses statistiques. |
| `!reset` / `!session` | Réinitialise ou inspecte la session conversationnelle. |
| `!web` | Lance le serveur HTTP auxiliaire, si ce mode est nécessaire. |

## Architecture

Le point d’entrée `iona.py` distribue les commandes vers les couches suivantes :

```text
iona.py
├── core/router.py                 routage calcul / RAG / conversation
├── modules/calculs/               dalle, poutre, poteau, semelle, chaînage
├── modules/rag/                   indexation ChromaDB et réponses sourcées
├── modules/conversation.py        Ollama, retries, modèle de secours, mémoire courte
├── modules/rapport/               rapport PDF
├── modules/web/                   API HTTP auxiliaire
└── utils/                         unités, validation et journalisation
```

Les fonctions de calcul sont déterministes et renvoient des dictionnaires structurés contenant les paramètres, les vérifications, les armatures proposées et un verdict. Le module `utils/normalisation.py` convertit les unités vers les conventions de référence du projet. Le module `utils/validateur.py` sépare les erreurs bloquantes des avertissements.

## Tests

Le script historique de référence peut être exécuté ainsi :

```bash
python tests/tests_calculs.py
```

Les régressions ciblées sont exécutables avec la bibliothèque standard :

```bash
python -m unittest discover -s tests -p 'test_*.py' -v
```

Ces tests couvrent notamment la conversion de charge permanente d’une dalle, le refus des géométries nulles, le routage des commandes explicites et la sélection d’un modèle Ollama portant un tag.

## Données locales et fichiers générés

ChromaDB, les journaux, les rapports PDF, les caches Python et les bases locales sont des artefacts d’exécution. Ils ne doivent pas être utilisés comme source de vérité du code. Les résultats générés doivent être inspectés avant partage et les fichiers contenant des données de projet doivent rester hors du contrôle de version.

## Limites connues

Le mode conversationnel dépend d’un serveur Ollama local et des modèles installés. Le RAG dépend d’une base ChromaDB locale et des embeddings disponibles. Le serveur web est un mode auxiliaire de démonstration et ne doit pas être exposé directement sur Internet sans authentification, limitation de débit et contrôle des fichiers entrants.

Les calculateurs implémentent des vérifications de pré-dimensionnement et des hypothèses simplifiées. Toute décision de construction exige une revue des hypothèses, des normes applicables, des combinaisons d’actions, des conditions de site et des plans par un professionnel compétent.
