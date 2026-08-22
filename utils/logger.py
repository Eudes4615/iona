"""
utils/logger.py — Projet Compagnon
Journal structuré de toutes les interactions de IONA.

Enrichissements v2 :
  - Rotation automatique des fichiers log (taille max configurable)
  - Niveaux de sévérité : INFO | WARNING | ERROR | ALERTE_SECURITE
  - Champ durée_ms : mesure le temps de réponse du LLM
  - Champ session_id : regroupe les entrées d'une même session
  - log_alerte() : canal dédié aux anomalies détectées sur chantier
  - get_stats() : métriques rapides sans parser tout le fichier
  - Écriture thread-safe (verrou pour usage concurrent futur)
  - Création automatique du dossier logs/ si absent
"""

import atexit
import json
import os
import queue
import threading
import uuid
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
BASE_DIR  = Path(__file__).resolve().parent.parent
LOGS_DIR  = BASE_DIR / "logs"
LOG_FILE  = LOGS_DIR / "iona.log"
ALERT_FILE = LOGS_DIR / "iona_alertes.log"   # canal séparé pour les alertes

MAX_LOG_SIZE_MB = 10          # rotation au-delà de cette taille
MAX_LOG_BACKUPS = 5           # nombre de fichiers de rotation conservés

# ---------------------------------------------------------------------------
# Session courante (identifiant unique par démarrage du processus)
# ---------------------------------------------------------------------------
SESSION_ID = str(uuid.uuid4())[:8]   # ex: "3f7a1c2b"

# ---------------------------------------------------------------------------
# Journalisation asynchrone
# ---------------------------------------------------------------------------
# Les calculs déposent les événements dans cette file puis reprennent
# immédiatement. Un seul consommateur effectue les opérations lentes :
# rotation, sérialisation et écriture disque.
_LogItem = tuple[Path, dict]
_log_queue: queue.Queue[_LogItem | object] = queue.Queue()
_log_worker: threading.Thread | None = None
_log_worker_lock = threading.Lock()
_LOG_STOP = object()

# Verrou conservé pour protéger les écritures synchrones internes et préserver
# la sécurité si plusieurs chemins d’écriture sont ajoutés ultérieurement.
_lock = threading.Lock()

# ---------------------------------------------------------------------------
# Initialisation du dossier logs/
# ---------------------------------------------------------------------------
def _init_logs_dir() -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)

_init_logs_dir()

# ---------------------------------------------------------------------------
# Rotation des fichiers log
# ---------------------------------------------------------------------------
def _rotation_si_necessaire(fichier: Path) -> None:
    """
    Si le fichier dépasse MAX_LOG_SIZE_MB, le renomme en .1, .2, etc.
    et crée un nouveau fichier vide.
    """
    if not fichier.exists():
        return
    taille_mb = fichier.stat().st_size / (1024 * 1024)
    if taille_mb < MAX_LOG_SIZE_MB:
        return

    # Décale les backups existants
    for i in range(MAX_LOG_BACKUPS - 1, 0, -1):
        ancien = fichier.with_suffix(f".log.{i}")
        nouveau = fichier.with_suffix(f".log.{i + 1}")
        if ancien.exists():
            ancien.rename(nouveau)

    # Renomme le fichier actuel en .1
    fichier.rename(fichier.with_suffix(".log.1"))


# ---------------------------------------------------------------------------
# Écriture disque effectuée uniquement par le consommateur
# ---------------------------------------------------------------------------
def _ecrire_sync(fichier: Path, entree: dict) -> None:
    """Écrit une entrée; cette fonction ne doit être appelée que par le worker."""
    with _lock:
        _rotation_si_necessaire(fichier)
        with open(fichier, "a", encoding="utf-8") as f:
            f.write(json.dumps(entree, ensure_ascii=False) + "\n")


_LOG_BATCH_SIZE = 128


def _ecrire_batch_sync(items: list[_LogItem]) -> None:
    """Regroupe les événements par fichier pour réduire l’I/O et la contention."""
    grouped: dict[Path, list[dict]] = {}
    for fichier, entree in items:
        grouped.setdefault(fichier, []).append(entree)

    with _lock:
        for fichier, entrees in grouped.items():
            try:
                _rotation_si_necessaire(fichier)
                lignes = []
                for entree in entrees:
                    try:
                        lignes.append(json.dumps(entree, ensure_ascii=False) + "\n")
                    except (TypeError, ValueError):
                        continue
                if lignes:
                    with open(fichier, "a", encoding="utf-8") as f:
                        f.writelines(lignes)
            except OSError:
                # Une erreur de log ne doit jamais interrompre un calcul métier.
                continue


def _log_worker_loop() -> None:
    while True:
        item = _log_queue.get()
        if item is _LOG_STOP:
            _log_queue.task_done()
            return

        batch = [item]
        stop_requested = False
        for _ in range(_LOG_BATCH_SIZE - 1):
            try:
                next_item = _log_queue.get_nowait()
            except queue.Empty:
                break
            if next_item is _LOG_STOP:
                stop_requested = True
                break
            batch.append(next_item)

        try:
            _ecrire_batch_sync(batch)
        finally:
            for _ in batch:
                _log_queue.task_done()
            if stop_requested:
                _log_queue.task_done()

        if stop_requested:
            return


def _ensure_log_worker() -> None:
    global _log_worker
    with _log_worker_lock:
        if _log_worker is None or not _log_worker.is_alive():
            _log_worker = threading.Thread(
                target=_log_worker_loop,
                name="iona-log-writer",
                daemon=True,
            )
            _log_worker.start()


def flush_logs() -> None:
    """Attend que toutes les entrées déjà déposées soient écrites sur disque."""
    _log_queue.join()


def shutdown_logs() -> None:
    """Vide la file et arrête proprement le worker, notamment à la sortie du processus."""
    global _log_worker
    worker = _log_worker
    if worker is None or not worker.is_alive():
        return
    flush_logs()
    _log_queue.put(_LOG_STOP)
    worker.join(timeout=5.0)
    _log_worker = None


def _ecrire(fichier: Path, entree: dict) -> None:
    """Dépose une entrée sans effectuer d’I/O dans le thread appelant."""
    _ensure_log_worker()
    _log_queue.put_nowait((fichier, entree))


atexit.register(shutdown_logs)


# ---------------------------------------------------------------------------
# Fonction principale : log()
# ---------------------------------------------------------------------------
def log(
    module: str,
    user_input: str,
    output: str = "",
    error: str = "",
    duree_ms: int | None = None,
    niveau: str = "INFO",
    meta: dict | None = None,
) -> None:
    """
    Enregistre une interaction dans iona.log.

    Args:
        module    : Nom du module émetteur ("conversation", "calcul", "rag", "router").
        user_input: Message ou donnée d'entrée.
        output    : Réponse ou résultat produit.
        error     : Message d'erreur éventuel (vide si succès).
        duree_ms  : Durée de traitement en millisecondes (optionnel).
        niveau    : "INFO" | "WARNING" | "ERROR".
        meta      : Dictionnaire libre pour des données contextuelles supplémentaires.
    """
    if error and niveau == "INFO":
        niveau = "ERROR"

    entree = {
        "timestamp":  datetime.now().isoformat(),
        "session_id": SESSION_ID,
        "niveau":     niveau,
        "module":     module,
        "input":      user_input,
        "output":     output,
        "error":      error,
    }
    if duree_ms is not None:
        entree["duree_ms"] = duree_ms
    if meta:
        entree["meta"] = meta

    _ecrire(LOG_FILE, entree)


# ---------------------------------------------------------------------------
# Canal dédié aux alertes de sécurité structurelle
# ---------------------------------------------------------------------------
def log_alerte(
    type_alerte: str,
    description: str,
    valeur_detectee: float | str | None = None,
    valeur_limite: float | str | None = None,
    element: str = "",
    action_recommandee: str = "",
) -> None:
    """
    Enregistre une anomalie ou un écart détecté sur un élément structurel.
    Ces entrées vont dans iona_alertes.log EN PLUS de iona.log.

    Args:
        type_alerte       : Ex: "FLECHE_DEPASSEE", "SECTION_INSUFFISANTE".
        description       : Description lisible de l'anomalie.
        valeur_detectee   : La valeur calculée qui pose problème.
        valeur_limite      : La valeur limite réglementaire.
        element           : L'élément concerné (ex: "poutre IPE200, travée 3").
        action_recommandee: Ce que l'ingénieur devrait vérifier.
    """
    entree = {
        "timestamp":          datetime.now().isoformat(),
        "session_id":         SESSION_ID,
        "niveau":             "ALERTE_SECURITE",
        "type_alerte":        type_alerte,
        "element":            element,
        "description":        description,
        "valeur_detectee":    valeur_detectee,
        "valeur_limite":      valeur_limite,
        "action_recommandee": action_recommandee,
    }
    # Écrit dans les deux fichiers
    _ecrire(ALERT_FILE, entree)
    _ecrire(LOG_FILE, entree)


# ---------------------------------------------------------------------------
# Décorateur : mesure automatique du temps d'exécution
# ---------------------------------------------------------------------------
def chrono(module: str):
    """
    Décorateur qui log automatiquement la durée d'une fonction.

    Usage :
        @chrono("calcul")
        def verifier_poutre(données):
            ...
    """
    def decorator(func):
        def wrapper(*args, **kwargs):
            debut = datetime.now()
            try:
                resultat = func(*args, **kwargs)
                duree = int((datetime.now() - debut).total_seconds() * 1000)
                log(
                    module=module,
                    user_input=f"{func.__name__}({args[:1]})",
                    output="OK",
                    duree_ms=duree,
                )
                return resultat
            except Exception as e:
                duree = int((datetime.now() - debut).total_seconds() * 1000)
                log(
                    module=module,
                    user_input=f"{func.__name__}({args[:1]})",
                    error=str(e),
                    duree_ms=duree,
                    niveau="ERROR",
                )
                raise
        return wrapper
    return decorator


# ---------------------------------------------------------------------------
# Statistiques rapides
# ---------------------------------------------------------------------------
def get_stats(fichier: Path = LOG_FILE) -> dict:
    """
    Retourne des métriques agrégées sans charger tout le fichier en mémoire.

    Returns:
        dict avec : total, par_module, erreurs, alertes, duree_moyenne_ms
    """
    stats: dict = {
        "total":            0,
        "erreurs":          0,
        "alertes_securite": 0,
        "par_module":       {},
        "duree_totale_ms":  0,
        "duree_count":      0,
    }

    if not fichier.exists():
        return stats

    with open(fichier, encoding="utf-8") as f:
        for ligne in f:
            ligne = ligne.strip()
            if not ligne:
                continue
            try:
                entree = json.loads(ligne)
            except json.JSONDecodeError:
                continue

            stats["total"] += 1
            niveau  = entree.get("niveau", "INFO")
            module  = entree.get("module", "inconnu")
            duree   = entree.get("duree_ms")

            if niveau == "ERROR":
                stats["erreurs"] += 1
            if niveau == "ALERTE_SECURITE":
                stats["alertes_securite"] += 1

            stats["par_module"][module] = stats["par_module"].get(module, 0) + 1

            if duree is not None:
                stats["duree_totale_ms"] += duree
                stats["duree_count"]     += 1

    if stats["duree_count"] > 0:
        stats["duree_moyenne_ms"] = round(
            stats["duree_totale_ms"] / stats["duree_count"]
        )
    else:
        stats["duree_moyenne_ms"] = None

    del stats["duree_totale_ms"]
    del stats["duree_count"]
    return stats


# ---------------------------------------------------------------------------
# Lecture des dernières entrées (debug / interface)
# ---------------------------------------------------------------------------
def get_derniers_logs(n: int = 20, niveau: str | None = None) -> list[dict]:
    """
    Retourne les n dernières entrées du log, filtrées par niveau si fourni.

    Args:
        n      : Nombre maximum d'entrées à retourner.
        niveau : Filtre optionnel ("ERROR", "ALERTE_SECURITE", etc.).
    """
    if not LOG_FILE.exists():
        return []

    entrees = []
    with open(LOG_FILE, encoding="utf-8") as f:
        for ligne in f:
            ligne = ligne.strip()
            if not ligne:
                continue
            try:
                entree = json.loads(ligne)
                if niveau is None or entree.get("niveau") == niveau:
                    entrees.append(entree)
            except json.JSONDecodeError:
                continue

    return entrees[-n:]


# ---------------------------------------------------------------------------
# Point d'entrée rapide (python logger.py)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    # Test des fonctions principales
    log("test", "message de test", output="réponse de test", duree_ms=42)
    log("test", "simulation erreur", error="ConnectionRefusedError", niveau="ERROR")
    log_alerte(
        type_alerte="FLECHE_DEPASSEE",
        description="La flèche calculée dépasse la limite L/350",
        valeur_detectee=18.4,
        valeur_limite=14.3,
        element="Poutre IPE200 — Travée principale",
        action_recommandee="Augmenter la section ou réduire la portée",
    )
    stats = get_stats()
    print("\n=== Stats iona.log ===")
    for k, v in stats.items():
        print(f"  {k:<22} : {v}")
    print()
    print("=== 3 derniers logs ===")
    for entree in get_derniers_logs(3):
        print(f"  [{entree['niveau']}] {entree['module']} — {entree.get('input','')[:50]}")