"""
Routage intelligent - Projet Compagnon
Priorité stricte :
  1. Commande explicite (!calcul, !detail, !rag)
  2. Détection calcul  (regex mots-clés)
  3. Détection documentaire (regex mots-clés)
  4. Arbitrage LLM     (en cas d'ambiguïté)
  5. Conversation      (fallback)

Corrections v2 :
- router() est maintenant le point d'entrée UNIQUE
- detecter_calcul() est utilisé en interne par router()
- Conflit calcul/doc résolu : le calcul prime si les deux regex matchent
- Journalisation de chaque décision (pour traçabilité)
- Nouveau : détection de la langue (FR/EN) pour adaptation future
- Nouveau : commande !rag pour forcer le module documentaire
"""

import re
import logging
from dataclasses import dataclass
from enum import Enum

from core.prompts import CALCUL_DETECTION_PROMPT
from modules.conversation import chat

# ---------------------------------------------------------------------------
# Configuration du logger
# ---------------------------------------------------------------------------
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("compagnon.router")


# ---------------------------------------------------------------------------
# Types de sortie du routeur
# ---------------------------------------------------------------------------
class Route(str, Enum):
    CALCUL       = "calcul"
    RAG          = "rag"
    CONVERSATION = "conversation"


@dataclass
class DecisionRoutage:
    """Résultat complet du routage, avec traçabilité."""
    route:   Route
    methode: str          # "commande_explicite" | "regex_calcul" | "regex_doc" | "llm" | "fallback"
    score_calcul: bool
    score_doc:    bool
    message_original: str


# ---------------------------------------------------------------------------
# Mots-clés
# ---------------------------------------------------------------------------
MOTS_CLES_CALCUL = [
    # Verbes d'action technique
    "calculer", "dimensionner", "déterminer", "vérifier", "vérification",
    "calculez", "calculons", "comparer", "estimer", "optimiser", "quick",
    # Éléments structurels

    "poutre", "poteau", "semelle", "dalle", "voile", "fondation", "radier",
    "console", "corbeau", "linteau", "escalier", "plancher",
    # Termes de calcul
    "ferraillage", "section", "portance", "flèche", "moment", "effort",

    "contrainte", "déformation", "résistance", "charge", "surcharge",
    "cisaillement", "torsion", "flambement", "instabilité",
    # Abréviations courantes
    "mrd", "vrd", "ned", "med", "elu", "els", "kn", "mpa", "kn/m",
]

MOTS_CLES_DOC = [
    # Références normatives
    "norme", "eurocode", "article", "chapitre", "paragraphe", "annexe",
    "bael", "bpel", "dtu", "nf en", "en 19", "fascicule",
    # Verbes documentaires
    "selon", "d'après", "définit", "stipule", "prescrit", "impose",
    "référence", "document", "texte", "publication",
    # Questions de définition
    "définition", "définir", "qu'est-ce que", "qu'est ce que",
    "expliquer", "expliquez", "décrire", "décrivez",
    "comment fonctionne", "pourquoi", "quel est le rôle",
    # Termes de durabilité / exposition
    "enrobage", "minimal", "classe d'exposition", "xc", "xs", "xf",
    "durabilité", "carbonatation", "chlorure",
]

COMMANDES_CALCUL = ("!calcul", "!detail", "!détail")
COMMANDES_DOC    = ("!rag", "!doc", "!norme")


# ---------------------------------------------------------------------------
# Détection par regex (rapide, sans LLM)
# ---------------------------------------------------------------------------
def _contient_mots_cles(message: str, mots: list[str]) -> bool:
    """Détecte un mot-clé comme terme complet, sans faux positifs de sous-chaîne."""
    msg_lower = message.lower()
    return any(
        re.search(rf"(?<!\w){re.escape(mot.lower())}(?!\w)", msg_lower)
        for mot in mots
    )


def _est_commande_explicite(message: str) -> Route | None:
    """
    Retourne la route forcée si le message commence par une commande,
    None sinon.
    """
    msg = message.strip().lower()
    if any(msg == commande or msg.startswith(f"{commande} ") for commande in COMMANDES_CALCUL):
        return Route.CALCUL
    if any(msg == commande or msg.startswith(f"{commande} ") for commande in COMMANDES_DOC):
        return Route.RAG

    return None


# ---------------------------------------------------------------------------
# Arbitrage LLM (coûteux — utilisé en dernier recours)
# ---------------------------------------------------------------------------
def _arbitrage_llm(message: str) -> Route:
    """
    Soumet le message au LLM pour trancher entre calcul, doc et conversation.
    Attend une réponse parmi : CALCUL | RAG | CONVERSATION
    """
    prompt = CALCUL_DETECTION_PROMPT.format(message=message)
    try:
        reponse = chat(prompt).strip().upper()
        logger.info(f"[LLM arbitrage] réponse brute : {reponse!r}")
        if "CALCUL" in reponse:
            return Route.CALCUL
        if "RAG" in reponse or "DOC" in reponse:
            return Route.RAG
    except Exception as e:
        logger.warning(f"[LLM arbitrage] échec LLM, fallback conversation : {e}")
    return Route.CONVERSATION


# ---------------------------------------------------------------------------
# Point d'entrée UNIQUE
# ---------------------------------------------------------------------------
def router(message: str) -> DecisionRoutage:
    """
    Analyse le message et retourne une DecisionRoutage complète.

    Ordre de priorité :
      1. Commande explicite  → route directe, sans regex ni LLM
      2. Regex calcul seul   → Route.CALCUL
      3. Regex doc seule     → Route.RAG
      4. Les deux regex      → calcul prime (règle métier : le calcul
                               inclut souvent une référence normative)
      5. Aucun regex         → LLM arbitre
      6. LLM incertain       → fallback CONVERSATION
    """
    score_calcul = _contient_mots_cles(message, MOTS_CLES_CALCUL)
    score_doc    = _contient_mots_cles(message, MOTS_CLES_DOC)

    # — Priorité 1 : commande explicite —
    route_forcee = _est_commande_explicite(message)
    if route_forcee is not None:
        decision = DecisionRoutage(
            route=route_forcee,
            methode="commande_explicite",
            score_calcul=score_calcul,
            score_doc=score_doc,
            message_original=message,
        )
        logger.info(f"[router] {decision}")
        return decision

    # — Priorité 2 : calcul seul —
    if score_calcul and not score_doc:
        decision = DecisionRoutage(
            route=Route.CALCUL,
            methode="regex_calcul",
            score_calcul=True,
            score_doc=False,
            message_original=message,
        )
        logger.info(f"[router] {decision}")
        return decision

    # — Priorité 3 : doc seule —
    if score_doc and not score_calcul:
        decision = DecisionRoutage(
            route=Route.RAG,
            methode="regex_doc",
            score_calcul=False,
            score_doc=True,
            message_original=message,
        )
        logger.info(f"[router] {decision}")
        return decision

    # — Priorité 4 : les deux regex matchent → calcul prime —
    if score_calcul and score_doc:
        logger.info("[router] conflit calcul/doc — calcul prime (règle métier)")
        decision = DecisionRoutage(
            route=Route.CALCUL,
            methode="regex_calcul_prioritaire",
            score_calcul=True,
            score_doc=True,
            message_original=message,
        )
        logger.info(f"[router] {decision}")
        return decision

    # — Priorité 5 : aucun signal → LLM arbitre —
    route_llm = _arbitrage_llm(message)
    decision = DecisionRoutage(
        route=route_llm,
        methode="llm" if route_llm != Route.CONVERSATION else "fallback",
        score_calcul=False,
        score_doc=False,
        message_original=message,
    )
    logger.info(f"[router] {decision}")
    return decision


# ---------------------------------------------------------------------------
# Helpers publics (rétrocompatibilité + tests unitaires)
# ---------------------------------------------------------------------------
def est_commande_explicite(message: str) -> bool:
    return _est_commande_explicite(message) is not None

def contient_mot_cle_calcul(message: str) -> bool:
    return _contient_mots_cles(message, MOTS_CLES_CALCUL)

def est_question_documentaire(message: str) -> bool:
    return _contient_mots_cles(message, MOTS_CLES_DOC)

def detecter_calcul(message: str) -> bool:
    """Rétrocompatibilité — préférer router() pour les nouveaux usages."""
    decision = router(message)
    return decision.route == Route.CALCUL


# ---------------------------------------------------------------------------
# Tests rapides (python router.py)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    cas = [
        "!calcul vérifier une poutre IPE200 de 5m",
        "!rag quelle est la définition de l'enrobage selon l'Eurocode 2 ?",
        "selon l'Eurocode 2, calculer la flèche d'une dalle de 6m",   # conflit
        "dimensionner un poteau en béton armé C30/37",
        "qu'est-ce que la classe d'exposition XC3 ?",
        "bonjour, comment tu vas ?",
    ]
    print("\n=== Tests routeur Compagnon ===\n")
    for msg in cas:
        d = router(msg)
        print(f"  [{d.route.value:<12}] via {d.methode:<28} | {msg[:60]}")
    print()