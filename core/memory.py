"""
core/memory.py — Projet Compagnon
Gestion de la mémoire conversationnelle de IONA.

Architecture à deux niveaux :
  - Mémoire courte  : historique brut des N derniers tours (dans conversation.py)
  - Mémoire longue  : résumés glissants + faits techniques extraits (ici)

Enrichissements v2 :
  - Résumé glissant : les N derniers tours → 1 résumé compressé
  - Résumé cumulatif : résumés précédents + nouveau résumé → 1 résumé maître
  - Extraction de faits techniques (JSON structuré via LLM)
  - Persistance sur disque (iona_memory.json) — survit aux redémarrages
  - Chargement automatique au démarrage
  - Cohérence avec prompts.py (RESUME_PROMPT, EXTRACTION_MEMOIRE_PROMPT)
  - Cohérence avec logger.py
"""

from __future__ import annotations
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Callable

from utils.logger import log

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
MAX_TURNS        = 6     # nombre de tours avant déclenchement du résumé
MAX_RESUME_CHARS = 800   # taille max du résumé maître (évite la dérive)
MEMORY_FILE      = Path(__file__).resolve().parent.parent / "logs" / "iona_memory.json"

# ---------------------------------------------------------------------------
# Type simple pour un tour de conversation
# ---------------------------------------------------------------------------
Turn = dict   # {"role": "user"|"assistant", "content": str, "timestamp": str}


# ---------------------------------------------------------------------------
# Classe principale
# ---------------------------------------------------------------------------
class MemoryManager:
    """
    Gère la mémoire longue de IONA sur une session et entre les sessions.

    Usage :
        mem = MemoryManager(llm_call=chat)
        mem.ajouter_tour("user", "Vérifier une poutre IPE200 de 5m")
        mem.ajouter_tour("assistant", "D'accord, voici les résultats...")
        contexte = mem.contexte_pour_llm()   # injecté dans chaque appel LLM
    """

    def __init__(self, llm_call: Callable[[str], str] | None = None):
        self._llm_call      = llm_call
        self._tours: list[Turn] = []          # historique brut de la session
        self._resume_maitre: str = ""         # résumé cumulatif inter-sessions
        self._faits: list[dict] = []          # faits techniques extraits
        self._tours_depuis_resume: int = 0
        self._charger_depuis_disque()

    # ------------------------------------------------------------------
    # API publique
    # ------------------------------------------------------------------

    def ajouter_tour(self, role: str, contenu: str) -> None:
        """Ajoute un tour à l'historique et déclenche le résumé si nécessaire."""
        tour: Turn = {
            "role":      role,
            "content":   contenu,
            "timestamp": datetime.now().isoformat(),
        }
        self._tours.append(tour)
        self._tours_depuis_resume += 1

        if self._tours_depuis_resume >= MAX_TURNS:
            self._declencher_resume()

    def contexte_pour_llm(self) -> str:
        """
        Retourne le contexte à injecter dans chaque appel LLM.
        Format : résumé maître (si existant) + tours récents bruts.
        """
        parties = []
        if self._resume_maitre:
            parties.append(f"[Résumé de la session]\n{self._resume_maitre}")
        if self._faits:
            faits_str = "\n".join(
                f"- {f.get('projet','?')} : {', '.join(f.get('decisions', []))}"
                for f in self._faits[-3:]   # 3 faits les plus récents
            )
            parties.append(f"[Faits techniques mémorisés]\n{faits_str}")
        if self._tours:
            recents = self._tours[-MAX_TURNS:]
            tours_str = "\n".join(
                f"{t['role'].upper()} : {t['content']}" for t in recents
            )
            parties.append(f"[Échange récent]\n{tours_str}")
        return "\n\n".join(parties)

    def reinitialiser_session(self) -> None:
        """Vide l'historique de session (mais conserve le résumé maître et les faits)."""
        self._tours = []
        self._tours_depuis_resume = 0

    def tout_reinitialiser(self) -> None:
        """Efface toute la mémoire, y compris le disque."""
        self._tours = []
        self._resume_maitre = ""
        self._faits = []
        self._tours_depuis_resume = 0
        self._sauvegarder_sur_disque()

    def get_resume(self) -> str:
        return self._resume_maitre

    def get_faits(self) -> list[dict]:
        return self._faits.copy()

    def get_stats(self) -> dict:
        return {
            "tours_session":          len(self._tours),
            "tours_depuis_resume":    self._tours_depuis_resume,
            "longueur_resume_chars":  len(self._resume_maitre),
            "nb_faits_extraits":      len(self._faits),
            "fichier_memoire":        str(MEMORY_FILE),
        }

    # ------------------------------------------------------------------
    # Résumé glissant
    # ------------------------------------------------------------------

    def _declencher_resume(self) -> None:
        """
        Résume les MAX_TURNS derniers tours via le LLM,
        puis fusionne avec le résumé maître existant.
        """
        if self._llm_call is None:
            # Pas de LLM disponible : résumé textuel simple
            self._resume_maitre = self._resume_simple()
            self._tours_depuis_resume = 0
            return

        from core.prompts import RESUME_PROMPT, EXTRACTION_MEMOIRE_PROMPT

        # 1. Résumé des tours récents
        tours_recents = self._tours[-MAX_TURNS:]
        historique_str = "\n".join(
            f"{t['role'].upper()} : {t['content']}" for t in tours_recents
        )

        nouveau_resume = self._appel_llm_securise(
            RESUME_PROMPT.format(history=historique_str),
            fallback=self._resume_simple(),
        )

        # 2. Fusion avec le résumé maître
        if self._resume_maitre:
            fusion_prompt = (
                f"Fusionne ces deux résumés en 3 phrases maximum.\n\n"
                f"Résumé existant :\n{self._resume_maitre}\n\n"
                f"Nouveau résumé :\n{nouveau_resume}"
            )
            self._resume_maitre = self._appel_llm_securise(
                fusion_prompt,
                fallback=nouveau_resume,
            )
        else:
            self._resume_maitre = nouveau_resume

        # Tronque si dérive
        if len(self._resume_maitre) > MAX_RESUME_CHARS:
            self._resume_maitre = self._resume_maitre[:MAX_RESUME_CHARS] + "…"

        # 3. Extraction de faits techniques
        try:
            json_brut = self._appel_llm_securise(
                EXTRACTION_MEMOIRE_PROMPT.format(history=historique_str),
                fallback="{}",
            )
            json_brut = json_brut.strip().lstrip("```json").lstrip("```").rstrip("```")
            fait = json.loads(json_brut)
            if isinstance(fait, dict) and fait:
                fait["timestamp"] = datetime.now().isoformat()
                self._faits.append(fait)
        except (json.JSONDecodeError, Exception):
            pass   # L'extraction de faits est optionnelle — on ne plante pas

        self._tours_depuis_resume = 0
        self._sauvegarder_sur_disque()

        log(
            module="memory",
            user_input=f"résumé après {MAX_TURNS} tours",
            output=f"{len(self._resume_maitre)} chars — {len(self._faits)} faits",
        )

    def _resume_simple(self) -> str:
        """Résumé sans LLM : concatène les 3 derniers contenus utilisateur."""
        messages_user = [
            t["content"] for t in self._tours[-MAX_TURNS:] if t["role"] == "user"
        ]
        return "Sujets abordés : " + " | ".join(messages_user[-3:])

    def _appel_llm_securise(self, prompt: str, fallback: str) -> str:
        """Appelle le LLM avec gestion d'erreur — retourne fallback si échec."""
        try:
            return self._llm_call(prompt).strip()
        except Exception as e:
            log("memory", prompt[:80], error=str(e))
            return fallback

    # ------------------------------------------------------------------
    # Persistance disque
    # ------------------------------------------------------------------

    def _sauvegarder_sur_disque(self) -> None:
        """Sauvegarde le résumé maître et les faits dans iona_memory.json."""
        try:
            MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
            donnees = {
                "resume_maitre":    self._resume_maitre,
                "faits":            self._faits,
                "derniere_maj":     datetime.now().isoformat(),
            }
            with open(MEMORY_FILE, "w", encoding="utf-8") as f:
                json.dump(donnees, f, ensure_ascii=False, indent=2)
        except Exception as e:
            log("memory", "sauvegarde", error=str(e))

    def _charger_depuis_disque(self) -> None:
        """Charge le résumé maître et les faits au démarrage."""
        if not MEMORY_FILE.exists():
            return
        try:
            with open(MEMORY_FILE, encoding="utf-8") as f:
                donnees = json.load(f)
            self._resume_maitre = donnees.get("resume_maitre", "")
            self._faits         = donnees.get("faits", [])
            log("memory", "chargement",
                output=f"{len(self._resume_maitre)} chars — {len(self._faits)} faits")
        except Exception as e:
            log("memory", "chargement", error=str(e))


# ---------------------------------------------------------------------------
# Fonction utilitaire rétrocompatible (ancienne API)
# ---------------------------------------------------------------------------
def summarize(history: list[str], llm_call: Callable[[str], str]) -> str:
    """
    Rétrocompatibilité avec l'ancienne signature.
    Préférer MemoryManager pour les nouveaux usages.

    Args:
        history  : Liste de chaînes (tours bruts).
        llm_call : Fonction LLM (str → str).

    Returns:
        Résumé textuel de l'historique.
    """
    if len(history) < MAX_TURNS:
        return "\n".join(history)

    from core.prompts import RESUME_PROMPT
    full_history = "\n".join(history[-MAX_TURNS:])
    try:
        return llm_call(RESUME_PROMPT.format(history=full_history)).strip()
    except Exception:
        return "\n".join(history[-3:])


# ---------------------------------------------------------------------------
# Tests rapides (python memory.py)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    # Simule un LLM qui retourne un résumé fictif
    def faux_llm(prompt: str) -> str:
        if "Fusionne" in prompt:
            return "Résumé fusionné : vérification poutre IPE200 conforme ELU/ELS."
        if "Extrait" in prompt or "faits" in prompt.lower():
            return json.dumps({
                "projet": "Bâtiment R+2 Cotonou",
                "elements": ["poutre IPE200", "portée 5m"],
                "normes": ["EN 1992-1-1"],
                "decisions": ["section validée ELU", "flèche conforme L/250"],
                "alertes": [],
            })
        return "Résumé : discussion sur le dimensionnement d'une poutre en BA."

    mem = MemoryManager(llm_call=faux_llm)

    # Simule MAX_TURNS + 2 tours
    for i in range(MAX_TURNS + 2):
        mem.ajouter_tour("user",      f"Question technique n°{i+1}")
        mem.ajouter_tour("assistant", f"Réponse technique n°{i+1}")

    print("\n=== Stats mémoire ===")
    for k, v in mem.get_stats().items():
        print(f"  {k:<30} : {v}")

    print("\n=== Contexte LLM ===")
    ctx = mem.contexte_pour_llm()
    print(ctx[:400] + ("…" if len(ctx) > 400 else ""))
    print()