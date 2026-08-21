"""
modules/conversation.py — Projet Compagnon
Couche de communication avec le LLM local (Ollama).

Enrichissements v2 :
  - Historique de conversation multi-tours (mémoire courte)
  - Retry automatique avec backoff exponentiel
  - Streaming optionnel (pour affichage progressif dans les lunettes AR)
  - Support multi-modèle avec fallback automatique
  - Timeouts séparés (connexion / lecture)
  - Réponses de secours localisées par type d'erreur
  - Cohérence avec router.py (DecisionRoutage) et prompts.py
"""

import time
import logging
from typing import Generator

import ollama
from core.prompts import SYSTEM_PROMPT, CALCUL_RESULT_PROMPT, RAG_RESULT_PROMPT
from utils.logger import log

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
logger = logging.getLogger("compagnon.conversation")

# Modèles par ordre de préférence — si le premier échoue, on tente le suivant
MODELES_PREFERES = ["llama3.2", "llama3.1", "mistral", "phi3"]

# Paramètres de retry
MAX_RETRIES    = 3
BACKOFF_BASE   = 1.5   # secondes (x1.5^tentative)

# Paramètres Ollama
TIMEOUT_CONNECT = 10   # secondes pour établir la connexion
TIMEOUT_READ    = 45   # secondes pour recevoir la réponse complète

# Paramètres de génération
OPTIONS_GENERATION = {
    "temperature": 0.3,     # faible = réponses plus déterministes (bon pour le GC)
    "top_p": 0.9,
    "num_predict": 1024,    # longueur max de la réponse
}

# ---------------------------------------------------------------------------
# Historique de conversation (mémoire courte — session en cours)
# ---------------------------------------------------------------------------
class HistoriqueSession:
    """
    Conserve les N derniers échanges pour donner un contexte multi-tours au LLM.
    La mémoire longue (entre sessions) est gérée par le module RAG.
    """
    def __init__(self, max_tours: int = 10):
        self.max_tours = max_tours
        self._messages: list[dict] = []

    def ajouter(self, role: str, contenu: str) -> None:
        self._messages.append({"role": role, "content": contenu})
        # Tronque si dépassement — garde toujours les paires user/assistant
        if len(self._messages) > self.max_tours * 2:
            self._messages = self._messages[-(self.max_tours * 2):]

    def construire_contexte(self) -> list[dict]:
        """Retourne l'historique formaté pour l'API Ollama."""
        return [{"role": "system", "content": SYSTEM_PROMPT}] + self._messages

    def reinitialiser(self) -> None:
        self._messages = []

    def est_vide(self) -> bool:
        return len(self._messages) == 0

    def __len__(self) -> int:
        return len(self._messages)


# Instance globale de session (une par processus / utilisateur)
_session = HistoriqueSession()


# ---------------------------------------------------------------------------
# Sélection du modèle disponible
# ---------------------------------------------------------------------------
def _detecter_modele_disponible() -> str | None:
    """
    Teste les modèles Ollama dans l'ordre de préférence.

    ``ollama.list()`` renvoie selon la version du client soit un objet
    ``ListResponse``, soit un dictionnaire. Les noms peuvent aussi contenir
    un tag, par exemple ``llama3.2:latest`` ; le nom réellement installé est
    retourné pour éviter de perdre ce tag lors de l'appel suivant.
    """
    try:
        reponse = ollama.list()
        modeles = getattr(reponse, "models", None)
        if modeles is None and isinstance(reponse, dict):
            modeles = reponse.get("models", [])

        noms = []
        for modele in modeles or []:
            nom = getattr(modele, "model", None)
            if nom is None and isinstance(modele, dict):
                nom = modele.get("model") or modele.get("name")
            if nom:
                noms.append(str(nom))

        for prefere in MODELES_PREFERES:
            for nom in noms:
                if nom == prefere or nom.startswith(f"{prefere}:"):
                    logger.info(f"[conversation] modèle sélectionné : {nom}")
                    return nom
    except Exception as e:
        logger.warning(f"[conversation] impossible de lister les modèles : {e}")
    return None


_modele_actif: str | None = None


def _get_modele() -> str:
    """Retourne le modèle actif, le détecte si pas encore initialisé."""
    global _modele_actif
    if _modele_actif is None:
        _modele_actif = _detecter_modele_disponible() or MODELES_PREFERES[0]
    return _modele_actif


# ---------------------------------------------------------------------------
# Gestion des erreurs — messages de secours localisés
# ---------------------------------------------------------------------------
def _message_secours(erreur: Exception) -> str:
    msg = str(erreur).lower()
    if "connection" in msg or "refused" in msg:
        return (
            "Je ne parviens pas à joindre le moteur IA local (Ollama). "
            "Vérifie qu'il est bien démarré (`ollama serve`)."
        )
    if "timeout" in msg:
        return (
            "Le modèle met trop de temps à répondre. "
            "Essaie de reformuler en une question plus courte, "
            "ou vérifie les ressources disponibles sur l'appareil."
        )
    if "model" in msg and ("not found" in msg or "pull" in msg):
        return (
            f"Le modèle '{_get_modele()}' n'est pas installé. "
            f"Lance : `ollama pull {_get_modele()}`"
        )
    return (
        "Je rencontre un problème technique. "
        "Peux-tu reformuler ta question ?"
    )


# ---------------------------------------------------------------------------
# Appel LLM — mode standard (avec retry)
# ---------------------------------------------------------------------------
def chat(
    prompt: str,
    utiliser_historique: bool = True,
) -> str:
    """
    Envoie un message au LLM et retourne la réponse texte.

    Args:
        prompt            : Le message de l'utilisateur.
        utiliser_historique: Si True, inclut l'historique de session (mode multi-tours).

    Returns:
        La réponse texte du modèle, ou un message de secours en cas d'erreur.
    """
    modele = _get_modele()

    # Construction des messages
    if utiliser_historique:
        # Une requête qui échoue ne doit pas laisser un message orphelin
        # dans le contexte des tours suivants.
        messages = _session.construire_contexte() + [
            {"role": "user", "content": prompt},
        ]
    else:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user",   "content": prompt},
        ]

    # Tentatives avec backoff exponentiel
    derniere_erreur: Exception | None = None
    for tentative in range(1, MAX_RETRIES + 1):
        try:
            logger.debug(f"[conversation] tentative {tentative}/{MAX_RETRIES} — modèle: {modele}")
            response = ollama.chat(
                model=modele,
                messages=messages,
                options={
                    **OPTIONS_GENERATION,
                    "timeout": TIMEOUT_READ,
                },
            )
            reply = response["message"]["content"].strip()

            # Mise à jour historique et journal
            if utiliser_historique:
                _session.ajouter("assistant", reply)
            log("conversation", prompt, reply)

            return reply

        except Exception as e:
            derniere_erreur = e
            logger.warning(f"[conversation] erreur tentative {tentative} : {e}")
            if tentative < MAX_RETRIES:
                delai = BACKOFF_BASE ** tentative
                logger.info(f"[conversation] retry dans {delai:.1f}s...")
                time.sleep(delai)

    # Toutes les tentatives ont échoué
    secours = _message_secours(derniere_erreur)
    log("conversation", prompt, error=str(derniere_erreur))
    logger.error(f"[conversation] échec après {MAX_RETRIES} tentatives : {derniere_erreur}")
    return secours


# ---------------------------------------------------------------------------
# Appel LLM — mode streaming (affichage progressif)
# ---------------------------------------------------------------------------
def chat_stream(
    prompt: str,
    utiliser_historique: bool = True,
) -> Generator[str, None, None]:
    """
    Version streaming de chat() — yield les tokens au fur et à mesure.
    Idéal pour l'affichage progressif dans les lunettes AR.

    Usage :
        for token in chat_stream("Vérifier la poutre IPE200"):
            afficher(token)
    """
    modele = _get_modele()

    if utiliser_historique:
        messages = _session.construire_contexte() + [
            {"role": "user", "content": prompt},
        ]
    else:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user",   "content": prompt},
        ]

    reponse_complete = []

    try:
        stream = ollama.chat(
            model=modele,
            messages=messages,
            stream=True,
            options=OPTIONS_GENERATION,
        )
        for chunk in stream:
            token = chunk.get("message", {}).get("content", "")
            if token:
                reponse_complete.append(token)
                yield token

        # Enregistre la réponse complète dans l'historique
        reply = "".join(reponse_complete).strip()
        if utiliser_historique:
            _session.ajouter("assistant", reply)
        log("conversation", prompt, reply)

    except Exception as e:
        secours = _message_secours(e)
        log("conversation", prompt, error=str(e))
        yield secours


# ---------------------------------------------------------------------------
# Appels spécialisés (résultats Module Vérité et RAG)
# ---------------------------------------------------------------------------
def presenter_resultat_calcul(
    donnees_entree: str,
    resultats_bruts: str,
) -> str:
    """
    Demande à IONA de présenter les résultats d'un calcul structurel.
    N'utilise PAS l'historique — contexte auto-suffisant.
    """
    prompt = CALCUL_RESULT_PROMPT.format(
        donnees_entree=donnees_entree,
        resultats_bruts=resultats_bruts,
    )
    return chat(prompt, utiliser_historique=False)


def presenter_resultat_rag(
    question: str,
    extraits: str,
) -> str:
    """
    Demande à IONA de présenter des extraits documentaires.
    N'utilise PAS l'historique — contexte auto-suffisant.
    """
    prompt = RAG_RESULT_PROMPT.format(
        question=question,
        extraits=extraits,
    )
    return chat(prompt, utiliser_historique=False)


# ---------------------------------------------------------------------------
# Gestion de session
# ---------------------------------------------------------------------------
def reinitialiser_session() -> None:
    """Vide l'historique de conversation (nouvelle session)."""
    _session.reinitialiser()
    logger.info("[conversation] session réinitialisée")


def get_historique() -> list[dict]:
    """Retourne l'historique brut (pour le module mémoire / RAG)."""
    return _session._messages.copy()


def get_stats_session() -> dict:
    """Retourne des métriques de la session en cours."""
    return {
        "tours": len(_session) // 2,
        "messages": len(_session),
        "modele": _get_modele(),
    }