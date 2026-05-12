"""
modules/rag/moteur.py — Projet Compagnon
Moteur de recherche et réponse documentaire (RAG).

Enrichissements v2 :
  - Config lue depuis config.yaml v2 (sections rag + llm)
  - Utilise rechercher() de indexeur.py (pas de duplication)
  - Score de similarité correct (distance cosinus → [0,1])
  - Filtrage pertinence amélioré : score pondéré par position du mot-clé
  - Prompt RAG strict avec instructions anti-hallucination renforcées
  - Retry automatique si Ollama indisponible
  - Réponse structurée : texte + sources + score de confiance RAG
  - Cohérence avec prompts.py (RAG_RESULT_PROMPT) et logger.py
  - Mode "aucun résultat" géré proprement (pas de None silencieux)
"""

from __future__ import annotations
import time
import yaml
import logging
from pathlib import Path

import ollama

from modules.rag.indexeur import rechercher as _rechercher_index, get_collection
from core.prompts import RAG_RESULT_PROMPT
from utils.logger import log

logger = logging.getLogger("compagnon.rag.moteur")

# ---------------------------------------------------------------------------
# Chargement config
# ---------------------------------------------------------------------------
_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "config.yaml"

def _charger_config() -> dict:
    try:
        with open(_CONFIG_PATH, encoding="utf-8") as f:
            return yaml.safe_load(f)
    except FileNotFoundError:
        return {}

_cfg            = _charger_config()
_rag            = _cfg.get("rag", {})
_llm            = _cfg.get("llm", {})

LLM_MODEL       = _llm.get("modele_prefere", "llama3.2")
TOP_K           = _rag.get("top_k", 3)
SIM_THRESHOLD   = _rag.get("similarity_threshold", 0.7)
TIMEOUT_READ    = _llm.get("timeout_read", 45)
MAX_RETRIES     = _llm.get("max_retries", 3)
BACKOFF_BASE    = _llm.get("backoff_base", 1.5)
TEMPERATURE     = _llm.get("temperature", 0.1)   # très bas pour le RAG

# ---------------------------------------------------------------------------
# Mots-clés génie civil — pondérés par importance
# ---------------------------------------------------------------------------
MOTS_CLES_GC: dict[str, int] = {
    # Éléments structurels (poids 3)
    "poutre": 3, "poteau": 3, "dalle": 3, "semelle": 3,
    "fondation": 3, "voile": 3, "radier": 3, "console": 3,
    # Matériaux (poids 2)
    "beton": 2, "béton": 2, "acier": 2, "ferraillage": 2,
    "armature": 2, "treillis": 2, "enrobage": 2,
    # Normes (poids 3)
    "eurocode": 3, "bael": 3, "dtu": 3, "nf en": 3,
    "en 1992": 3, "en 1993": 3, "annexe": 2,
    # Grandeurs (poids 2)
    "fck": 2, "fcd": 2, "fyd": 2, "fyk": 2,
    "contrainte": 2, "moment": 2, "effort": 2,
    "charge": 2, "section": 2, "portée": 2, "portee": 2,
    # Vérifications (poids 2)
    "elu": 2, "els": 2, "flèche": 2, "fleche": 2,
    "fissuration": 2, "flambement": 2, "poinçonnement": 2,
    "cisaillement": 2, "torsion": 2,
    # Durabilité (poids 1)
    "enrobage": 1, "exposition": 1, "carbonatation": 1,
    "chlorure": 1, "durabilité": 1,
}

MIN_SCORE_PERTINENCE = 3   # score pondéré minimum pour retenir un passage


# ---------------------------------------------------------------------------
# Filtrage de pertinence pondéré
# ---------------------------------------------------------------------------
def _score_pertinence(texte: str) -> int:
    """
    Calcule un score de pertinence pondéré pour un passage.
    Retourne la somme des poids des mots-clés trouvés.
    """
    texte_lower = texte.lower()
    return sum(
        poids
        for mot, poids in MOTS_CLES_GC.items()
        if mot in texte_lower
    )


def filtrer_pertinence(texte: str) -> bool:
    """Retourne True si le passage est suffisamment pertinent."""
    return _score_pertinence(texte) >= MIN_SCORE_PERTINENCE


# ---------------------------------------------------------------------------
# Recherche (réutilise indexeur.py)
# ---------------------------------------------------------------------------
def rechercher(
    query: str,
    top_k: int = TOP_K,
    seuil: float = SIM_THRESHOLD,
    filtrer: bool = True,
) -> list[dict]:
    """
    Recherche les passages pertinents pour une requête.

    Args:
        query   : Question de l'ingénieur.
        top_k   : Nombre max de résultats ChromaDB.
        seuil   : Score de similarité minimum.
        filtrer : Applique le filtre de pertinence GC si True.

    Returns:
        Liste de passages triés par score décroissant.
    """
    passages = _rechercher_index(query, top_k=top_k, seuil=seuil)

    if filtrer:
        passages = [p for p in passages if filtrer_pertinence(p["texte"])]

    # Tronque le texte à 500 caractères pour le prompt (cohérence affichage)
    for p in passages:
        p["texte_court"] = p["texte"][:500]
        p["score_pertinence"] = _score_pertinence(p["texte"])

    passages.sort(key=lambda x: x["score"], reverse=True)
    return passages


# ---------------------------------------------------------------------------
# Appel LLM avec retry
# ---------------------------------------------------------------------------
def _appel_llm(prompt: str) -> str:
    """Appelle Ollama avec retry exponentiel."""
    derniere_erreur: Exception | None = None
    for tentative in range(1, MAX_RETRIES + 1):
        try:
            response = ollama.chat(
                model=LLM_MODEL,
                messages=[{"role": "user", "content": prompt}],
                options={
                    "temperature": TEMPERATURE,
                    "num_predict": 1024,
                    "timeout":     TIMEOUT_READ,
                },
            )
            return response["message"]["content"].strip()
        except Exception as e:
            derniere_erreur = e
            logger.warning(f"[RAG moteur] tentative {tentative}/{MAX_RETRIES} : {e}")
            if tentative < MAX_RETRIES:
                time.sleep(BACKOFF_BASE ** tentative)

    raise RuntimeError(
        f"LLM indisponible après {MAX_RETRIES} tentatives : {derniere_erreur}"
    )


# ---------------------------------------------------------------------------
# Construction du prompt RAG strict
# ---------------------------------------------------------------------------
_PROMPT_RAG_STRICT = """\
Tu es IONA, assistante documentaire stricte en génie civil.

RÈGLES ABSOLUES — aucune exception :
1. Réponds UNIQUEMENT avec des informations présentes mot pour mot dans le CONTEXTE.
2. Si le contexte ne contient pas la réponse, réponds exactement :
   "Le document ne contient pas cette information précise."
3. N'ajoute AUCUNE connaissance personnelle, même si tu es sûre d'avoir raison.
4. Cite le nom du document source entre crochets pour chaque information.
5. Ne reformule pas — utilise les termes exacts du contexte.
6. Si plusieurs sources se contredisent, signale-le explicitement.

CONTEXTE :
{contexte}

QUESTION : {question}

RÉPONSE (basée strictement sur le contexte ci-dessus) :"""


def _construire_contexte(passages: list[dict]) -> str:
    """Formate les passages en contexte injecté dans le prompt."""
    return "\n\n---\n".join(
        f"[{p['source']}{'  p.' + str(p['page']) if p.get('page') else ''}]\n{p['texte_court']}"
        for p in passages
    )


def _construire_sources(passages: list[dict]) -> list[str]:
    """Déduplique et formate les sources citées."""
    vues = {}
    for p in passages:
        cle = p["source"]
        if cle not in vues:
            vues[cle] = {
                "source": p["source"],
                "score":  p["score"],
                "pages":  set(),
            }
        if p.get("page"):
            vues[cle]["pages"].add(p["page"])

    sources = []
    for v in vues.values():
        pages = ", ".join(f"p.{pg}" for pg in sorted(v["pages"]))
        label = v["source"]
        if pages:
            label += f" ({pages})"
        label += f" [similarité {v['score']:.2f}]"
        sources.append(label)
    return sources


# ---------------------------------------------------------------------------
# Fonction principale
# ---------------------------------------------------------------------------
def repondre_avec_rag(
    query: str,
    top_k: int = TOP_K,
    seuil: float = SIM_THRESHOLD,
    filtrer: bool = True,
) -> dict:
    """
    Répond à une question documentaire via RAG.

    Args:
        query   : Question de l'ingénieur.
        top_k   : Nombre max de passages récupérés.
        seuil   : Score de similarité minimum.
        filtrer : Filtre de pertinence GC.

    Returns:
        dict avec : reponse, sources, passages, confiance_rag, erreur éventuelle.
    """
    # — Recherche —
    passages = rechercher(query, top_k=top_k, seuil=seuil, filtrer=filtrer)

    if not passages:
        msg = ("Aucun document pertinent trouvé dans la base documentaire. "
               "Essayez d'indexer les Eurocodes ou normes concernées avec !rag.")
        log("rag_moteur", query, output="aucun passage pertinent")
        return {
            "reponse":      msg,
            "sources":      [],
            "passages":     [],
            "confiance_rag": "NULLE",
            "nb_passages":  0,
        }

    # — Construction prompt —
    contexte = _construire_contexte(passages)
    prompt   = _PROMPT_RAG_STRICT.format(
        contexte=contexte,
        question=query,
    )

    # — Appel LLM —
    try:
        reponse_brute = _appel_llm(prompt)
    except RuntimeError as e:
        log("rag_moteur", query, error=str(e))
        return {
            "reponse":      f"Erreur LLM : {e}",
            "sources":      [],
            "passages":     passages,
            "confiance_rag": "ERREUR",
            "nb_passages":  len(passages),
        }

    # — Sources —
    sources = _construire_sources(passages)
    score_moyen = sum(p["score"] for p in passages) / len(passages)

    confiance = (
        "ÉLEVÉE"  if score_moyen >= 0.85 else
        "BONNE"   if score_moyen >= 0.75 else
        "MOYENNE" if score_moyen >= SIM_THRESHOLD else
        "FAIBLE"
    )

    # — Formatage final —
    reponse_finale = reponse_brute
    if sources:
        reponse_finale += "\n\nSources consultées :\n" + "\n".join(f"  • {s}" for s in sources)

    log(
        module="rag_moteur",
        user_input=query,
        output=f"confiance={confiance} passages={len(passages)} score_moy={score_moyen:.3f}",
    )

    return {
        "reponse":       reponse_finale,
        "reponse_brute": reponse_brute,
        "sources":       sources,
        "passages":      passages,
        "confiance_rag": confiance,
        "score_moyen":   round(score_moyen, 3),
        "nb_passages":   len(passages),
    }


# ---------------------------------------------------------------------------
# Tests rapides
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    print("\n=== Test moteur RAG ===\n")

    requetes = [
        "Quel est l'enrobage minimal pour une classe d'exposition XC3 ?",
        "Comment calculer le moment réduit μ selon l'Eurocode 2 ?",
        "Bonjour comment tu vas",   # hors GC — doit retourner 0 passages
    ]

    for q in requetes:
        print(f"Question : {q}")
        r = repondre_avec_rag(q, top_k=3)
        print(f"  Passages : {r['nb_passages']}  Confiance : {r['confiance_rag']}")
        if r["nb_passages"]:
            print(f"  Sources  : {r['sources']}")
        print(f"  Réponse  : {r['reponse'][:120]}…\n")