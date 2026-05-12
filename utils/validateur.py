"""
utils/validateur.py — Projet Compagnon
Validation des paramètres d'entrée avant tout calcul structurel.

Enrichissements v2 :
  - Couverture complète : poutre, dalle, poteau, semelle, projet
  - Branché sur config.yaml v2 (section calcul_plages)
  - Résultat structuré : liste d'erreurs + warnings + résumé
  - Warnings (non bloquants) séparés des erreurs (bloquantes)
  - Vérifications de cohérence géométrique par élément
  - Décorateur @valider_avant pour protéger les fonctions de calcul
  - Cohérence avec normalisation.py (unités) et logger.py
"""

from __future__ import annotations
import os
import yaml
import functools
from dataclasses import dataclass, field
from pathlib import Path

from utils.logger import log

# ---------------------------------------------------------------------------
# Chargement config
# ---------------------------------------------------------------------------
_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "config.yaml"

def _charger_plages() -> dict:
    try:
        with open(_CONFIG_PATH, encoding="utf-8") as f:
            cfg = yaml.safe_load(f)
        return cfg.get("calcul_plages", {})
    except FileNotFoundError:
        # Plages de secours si config absente
        return {
            "fck_min": 20,   "fck_max": 90,
            "b_min": 150,    "b_max": 1000,
            "h_min": 200,    "h_max": 2000,
            "L_min": 500,    "L_max": 20000,
            "q_min": 0.0,    "q_max": 500.0,
            "h_dalle_min": 120, "h_dalle_max": 500,
            "Lx_min": 1000,  "Lx_max": 10000,
            "q_surf_min": 0, "q_surf_max": 20.0,
            "b_poteau_min": 200, "b_poteau_max": 1000,
            "l0_min": 1000,  "l0_max": 12000,
            "Nu_min": 0.0,   "Nu_max": 10000.0,
            "q_sol_min": 50, "q_sol_max": 500,
            "h_sem_min": 300, "a_poteau_min": 150,
        }

PLAGES = _charger_plages()

# ---------------------------------------------------------------------------
# Structure de résultat
# ---------------------------------------------------------------------------
@dataclass
class ResultatValidation:
    valide:   bool
    erreurs:  list[str] = field(default_factory=list)   # bloquantes
    warnings: list[str] = field(default_factory=list)   # non bloquantes
    element:  str = ""

    def ajouter_erreur(self, msg: str) -> None:
        self.erreurs.append(msg)
        self.valide = False

    def ajouter_warning(self, msg: str) -> None:
        self.warnings.append(msg)

    def to_dict(self) -> dict:
        return {
            "valide":     self.valide,
            "element":    self.element,
            "erreurs":    self.erreurs,
            "warnings":   self.warnings,
            "nb_erreurs": len(self.erreurs),
            "nb_warnings":len(self.warnings),
        }

    def __str__(self) -> str:
        lignes = [f"[{'OK' if self.valide else 'INVALIDE'}] {self.element}"]
        for e in self.erreurs:
            lignes.append(f"  ❌ {e}")
        for w in self.warnings:
            lignes.append(f"  ⚠️  {w}")
        return "\n".join(lignes)


# ---------------------------------------------------------------------------
# Noyau de validation
# ---------------------------------------------------------------------------
def _check_plage(
    rv: ResultatValidation,
    valeur: float,
    nom: str,
    cle_min: str,
    cle_max: str,
    bloquant: bool = True,
) -> None:
    mini = PLAGES.get(cle_min)
    maxi = PLAGES.get(cle_max)
    if mini is None or maxi is None:
        return
    if valeur < mini or valeur > maxi:
        msg = f"{nom} = {valeur} hors plage [{mini} ; {maxi}]"
        if bloquant:
            rv.ajouter_erreur(msg)
        else:
            rv.ajouter_warning(msg)


def _check_positif(rv: ResultatValidation, valeur: float, nom: str) -> None:
    if valeur is None:
        rv.ajouter_erreur(f"{nom} est None")
    elif valeur < 0:
        rv.ajouter_erreur(f"{nom} = {valeur} doit être ≥ 0")


def _check_strictement_positif(rv: ResultatValidation, valeur: float, nom: str) -> None:
    if valeur is None:
        rv.ajouter_erreur(f"{nom} est None")
    elif valeur <= 0:
        rv.ajouter_erreur(f"{nom} = {valeur} doit être > 0")


# ---------------------------------------------------------------------------
# Validation poutre
# ---------------------------------------------------------------------------
def valider_poutre(
    b: float, h: float, L: float, fck: float, q: float,
    g: float = 0.0,
) -> ResultatValidation:
    """
    Valide les paramètres d'entrée d'une poutre.

    Args:
        b   : Largeur (mm).
        h   : Hauteur (mm) — estimée ou imposée.
        L   : Portée (mm).
        fck : Résistance caractéristique béton (MPa).
        q   : Charge variable linéique (kN/m).
        g   : Charge permanente additionnelle (kN/m).
    """
    rv = ResultatValidation(valide=True, element="poutre")

    _check_plage(rv, b,   "b (largeur)",  "b_min",   "b_max")
    _check_plage(rv, h,   "h (hauteur)",  "h_min",   "h_max")
    _check_plage(rv, L,   "L (portée)",   "L_min",   "L_max")
    _check_plage(rv, fck, "fck",          "fck_min", "fck_max")
    _check_positif(rv, q, "q (charge variable)")
    _check_positif(rv, g, "g (charge permanente)")

    # Cohérence géométrique
    if h > 0 and L > 0 and h > L / 2:
        rv.ajouter_erreur(
            f"h = {h}mm semble excessif pour L = {L}mm (h > L/2). "
            "Vérifier les dimensions."
        )
    if b > 0 and h > 0 and h < b:
        rv.ajouter_warning(
            f"h ({h}mm) < b ({b}mm) — section en té ou dalle ? "
            "Confirmer la géométrie."
        )
    if b > 0 and h > 0 and h / b > 5:
        rv.ajouter_warning(
            f"Rapport h/b = {h/b:.1f} > 5 — risque de déversement latéral. "
            "Prévoir un maintien latéral."
        )
    if q == 0 and g == 0:
        rv.ajouter_warning("Aucune charge renseignée (q=0, g=0).")

    _logger_validation(rv)
    return rv


# ---------------------------------------------------------------------------
# Validation dalle
# ---------------------------------------------------------------------------
def valider_dalle(
    Lx: float, Ly: float, q: float, g: float = 0.0, fck: float = 25.0,
) -> ResultatValidation:
    """
    Valide les paramètres d'entrée d'une dalle pleine.

    Args:
        Lx, Ly : Portées (mm) — Lx doit être ≤ Ly.
        q      : Charge d'exploitation (kN/m²).
        g      : Charge permanente additionnelle (kN/m²).
        fck    : Résistance béton (MPa).
    """
    rv = ResultatValidation(valide=True, element="dalle")

    _check_plage(rv, Lx,  "Lx (portée x)", "Lx_min",     "Lx_max")
    _check_plage(rv, Ly,  "Ly (portée y)", "Lx_min",     "Lx_max")
    _check_plage(rv, q,   "q (exploitation)", "q_surf_min", "q_surf_max")
    _check_plage(rv, fck, "fck",           "fck_min",    "fck_max")
    _check_positif(rv, g, "g (permanente additionnelle)")

    if Lx > 0 and Ly > 0:
        if Lx > Ly:
            rv.ajouter_warning(
                f"Lx ({Lx}mm) > Ly ({Ly}mm) — par convention Lx est la petite portée. "
                "Les deux seront échangées automatiquement."
            )
        ratio = min(Lx, Ly) / max(Lx, Ly) if max(Lx, Ly) > 0 else 1
        if ratio < 0.5:
            rv.ajouter_warning(
                f"Rapport Lx/Ly = {ratio:.2f} < 0.5 — dalle très allongée. "
                "Vérifier si une dalle unidirectionnelle est plus adaptée."
            )

    if q == 0 and g == 0:
        rv.ajouter_warning("Aucune charge renseignée (q=0, g=0).")

    _logger_validation(rv)
    return rv


# ---------------------------------------------------------------------------
# Validation poteau
# ---------------------------------------------------------------------------
def valider_poteau(
    Nu: float, b: float, h: float, fck: float = 25.0, l0: float = 3000.0,
) -> ResultatValidation:
    """
    Valide les paramètres d'entrée d'un poteau.

    Args:
        Nu  : Effort normal ELU (kN).
        b, h: Dimensions section (mm).
        fck : Résistance béton (MPa).
        l0  : Longueur de flambement (mm).
    """
    rv = ResultatValidation(valide=True, element="poteau")

    _check_plage(rv, Nu,  "Nu (effort normal)", "Nu_min",       "Nu_max")
    _check_plage(rv, b,   "b (section)",        "b_poteau_min", "b_poteau_max")
    _check_plage(rv, h,   "h (section)",        "b_poteau_min", "b_poteau_max")
    _check_plage(rv, fck, "fck",                "fck_min",      "fck_max")
    _check_plage(rv, l0,  "l0 (flambement)",    "l0_min",       "l0_max")
    _check_strictement_positif(rv, Nu, "Nu")

    # Élancement rapide
    if b > 0 and l0 > 0:
        import math
        lambda_ = l0 / (b / math.sqrt(12))
        if lambda_ > 120:
            rv.ajouter_erreur(
                f"Élancement λ = {lambda_:.0f} > 120 — poteau très élancé. "
                "Revoir la longueur de flambement ou la section."
            )
        elif lambda_ > 80:
            rv.ajouter_warning(
                f"Élancement λ = {lambda_:.0f} > 80 — vérifier le flambement avec soin."
            )

    if b > 0 and h > 0 and max(b, h) / min(b, h) > 4:
        rv.ajouter_warning(
            f"Section très allongée (rapport {max(b,h)/min(b,h):.1f}). "
            "Préférer une section plus compacte."
        )

    _logger_validation(rv)
    return rv


# ---------------------------------------------------------------------------
# Validation semelle
# ---------------------------------------------------------------------------
def valider_semelle(
    Nu: float, q_sol: float, a: float, fck: float = 25.0,
) -> ResultatValidation:
    """
    Valide les paramètres d'entrée d'une semelle isolée.

    Args:
        Nu    : Effort normal ELU (kN).
        q_sol : Contrainte admissible sol (kPa).
        a     : Côté du poteau (mm).
        fck   : Résistance béton (MPa).
    """
    rv = ResultatValidation(valide=True, element="semelle")

    _check_plage(rv, q_sol, "q_sol (contrainte sol)", "q_sol_min", "q_sol_max")
    _check_plage(rv, a,     "a (côté poteau)",        "a_poteau_min", "b_poteau_max")
    _check_plage(rv, fck,   "fck",                    "fck_min",    "fck_max")
    _check_strictement_positif(rv, Nu, "Nu")
    _check_strictement_positif(rv, q_sol, "q_sol")

    # Sol très médiocre
    if 0 < q_sol < 80:
        rv.ajouter_warning(
            f"q_sol = {q_sol} kPa — sol médiocre. "
            "Envisager un radier général ou des fondations profondes."
        )

    _logger_validation(rv)
    return rv


# ---------------------------------------------------------------------------
# Validation projet complet (pour chainer_et_calculer)
# ---------------------------------------------------------------------------
CHAMPS_PROJET_REQUIS = [
    ("nom",               str),
    ("beton",             str),
    ("epaisseur_dalle",   (int, float)),
    ("portee_dalle",      (int, float)),
    ("largeur_dalle",     (int, float)),
    ("charge_permanente", (int, float)),
    ("charge_exploitation",(int, float)),
    ("portee_poutre_max", (int, float)),
    ("section_poutre_b",  (int, float)),
    ("section_poteau_b",  (int, float)),
    ("section_poteau_h",  (int, float)),
    ("contrainte_sol",    (int, float)),
]

def valider_projet(projet: dict) -> ResultatValidation:
    """Valide un dictionnaire projet avant chaînage complet."""
    rv = ResultatValidation(valide=True, element="projet")

    # Champs requis
    for champ, types in CHAMPS_PROJET_REQUIS:
        if champ not in projet:
            rv.ajouter_erreur(f"Champ manquant : '{champ}'")
        elif not isinstance(projet[champ], types):
            rv.ajouter_erreur(
                f"'{champ}' doit être de type {types} "
                f"(reçu : {type(projet[champ]).__name__})"
            )
        elif isinstance(projet[champ], (int, float)) and projet[champ] < 0:
            rv.ajouter_erreur(f"'{champ}' doit être ≥ 0 (reçu : {projet[champ]})")

    if not rv.valide:
        return rv

    # Validations croisées
    rv_dalle = valider_dalle(
        projet["portee_dalle"], projet["largeur_dalle"],
        projet["charge_exploitation"], projet["charge_permanente"],
    )
    rv_poteau = valider_poteau(
        Nu=100,   # valeur fictive — Nu réel calculé après descente
        b=projet["section_poteau_b"],
        h=projet["section_poteau_h"],
    )
    rv_semelle = valider_semelle(
        Nu=100,   # valeur fictive
        q_sol=projet["contrainte_sol"],
        a=projet["section_poteau_b"],
    )

    for rv_sub in (rv_dalle, rv_poteau, rv_semelle):
        rv.erreurs.extend(rv_sub.erreurs)
        rv.warnings.extend(rv_sub.warnings)
        if not rv_sub.valide:
            rv.valide = False

    _logger_validation(rv)
    return rv


# ---------------------------------------------------------------------------
# Logger interne
# ---------------------------------------------------------------------------
def _logger_validation(rv: ResultatValidation) -> None:
    if rv.erreurs or rv.warnings:
        log(
            module="validateur",
            user_input=rv.element,
            output=f"valide={rv.valide} erreurs={len(rv.erreurs)} warnings={len(rv.warnings)}",
            niveau="WARNING" if rv.erreurs else "INFO",
        )


# ---------------------------------------------------------------------------
# Décorateur @valider_avant
# ---------------------------------------------------------------------------
def valider_avant(fn_validation):
    """
    Décorateur qui exécute une fonction de validation avant le calcul.
    Si des erreurs sont détectées, retourne le résultat de validation
    sans exécuter la fonction de calcul.

    Usage :
        @valider_avant(lambda b, h, L, fck, q, **kw: valider_poutre(b, h, L, fck, q))
        def calculer_poutre(b, h, L, fck, q, ...):
            ...
    """
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            rv = fn_validation(*args, **kwargs)
            if not rv.valide:
                return {
                    "erreur":    "Paramètres invalides",
                    "details":   rv.erreurs,
                    "warnings":  rv.warnings,
                    "element":   rv.element,
                }
            return func(*args, **kwargs)
        return wrapper
    return decorator


# ---------------------------------------------------------------------------
# Fonction utilitaire : valider_plage (rétrocompatibilité)
# ---------------------------------------------------------------------------
def valider_plage(valeur: float, nom: str, mini: float, maxi: float) -> str | None:
    """Rétrocompatibilité avec l'ancienne API."""
    if valeur < mini or valeur > maxi:
        return f"{nom} = {valeur} hors plage [{mini} ; {maxi}]"
    return None


# ---------------------------------------------------------------------------
# Tests rapides
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    print("\n=== Tests validateur ===\n")

    cas = [
        ("Poutre OK",
         lambda: valider_poutre(b=250, h=500, L=5000, fck=25, q=15)),
        ("Poutre h > L/2",
         lambda: valider_poutre(b=250, h=3000, L=5000, fck=25, q=15)),
        ("Poutre fck hors plage",
         lambda: valider_poutre(b=250, h=500, L=5000, fck=10, q=15)),
        ("Dalle OK",
         lambda: valider_dalle(Lx=4000, Ly=5000, q=2.5, g=2.0)),
        ("Dalle Lx > Ly",
         lambda: valider_dalle(Lx=6000, Ly=4000, q=2.5)),
        ("Poteau OK",
         lambda: valider_poteau(Nu=800, b=300, h=300, l0=3000)),
        ("Poteau élancé",
         lambda: valider_poteau(Nu=800, b=200, h=200, l0=10000)),
        ("Semelle sol médiocre",
         lambda: valider_semelle(Nu=500, q_sol=60, a=300)),
    ]

    for label, fn in cas:
        rv = fn()
        statut = "✅ VALIDE" if rv.valide else "❌ INVALIDE"
        print(f"  {label:<25} {statut}")
        for e in rv.erreurs:
            print(f"    ❌ {e}")
        for w in rv.warnings:
            print(f"    ⚠️  {w}")
    print()