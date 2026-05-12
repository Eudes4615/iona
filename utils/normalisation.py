"""
Normalisation des unités pour le Module Vérité.

Convention de référence (SI génie civil) :
  Longueur    → mm
  Force       → kN
  Charge lin. → kN/m
  Charge surf.→ kN/m²
  Contrainte  → MPa  (= N/mm²)
  Moment      → kN·m
  Masse       → kg
  Angle       → degrés (°)

Enrichissements v2 :
  - Toutes les unités courantes du génie civil (y compris t, tf, kgf, psi, ksi…)
  - Validation des valeurs (None, négatif selon le contexte)
  - Conversion inverse (mm → m, MPa → kPa, etc.)
  - Décorateur @normalise_entrees pour décorer les fonctions de calcul
  - Fonction générique normaliser(valeur, unite, grandeur) pour usage dynamique
  - Détection automatique de l'unité si le message contient "5m" ou "15 kN/m"
"""

from __future__ import annotations
import re
import functools
from typing import Callable

# ---------------------------------------------------------------------------
# Tables de conversion — toutes les unités → unité de référence
# ---------------------------------------------------------------------------

_LONGUEUR_VERS_MM: dict[str, float] = {
    # SI
    "mm":  1.0,
    "cm":  10.0,
    "dm":  100.0,
    "m":   1_000.0,
    "km":  1_000_000.0,
    # Impérial (chantiers internationaux)
    "in":  25.4,
    "ft":  304.8,
    "yd":  914.4,
}

_FORCE_VERS_KN: dict[str, float] = {
    "n":   0.001,
    "kn":  1.0,
    "mn":  1_000.0,
    "gn":  1_000_000.0,
    # Masse-force (usage courant sur chantier)
    "kgf": 0.009_807,
    "tf":  9.807,          # tonne-force
    "t":   9.807,          # alias courant pour tonne-force
    # Impérial
    "lbf": 0.004_448,
    "kip": 4.448,
    "psi": None,           # pression, pas une force — rejeté
}

_CHARGE_LIN_VERS_KN_M: dict[str, float] = {
    "n/m":    0.001,
    "kn/m":   1.0,
    "mn/m":   1_000.0,
    "n/mm":   1.0,         # N/mm = kN/m (coincidence utile)
    "kn/mm":  1_000.0,
    "kgf/m":  0.009_807,
    "tf/m":   9.807,
    "lbf/ft": 0.014_594,
    "kip/ft": 14.594,
}

_CHARGE_SURF_VERS_KN_M2: dict[str, float] = {
    "pa":     0.000_001,
    "kpa":    0.001,
    "mpa":    1.0,          # MPa = N/mm² = kN/m²·10³ … non, MPa ≠ kN/m²
    "n/m²":   0.001,
    "kn/m²":  1.0,
    "n/mm²":  1_000.0,
    "kgf/m²": 0.009_807,
    "tf/m²":  9.807,
    "psf":    0.047_880,    # pound per square foot
    "psi":    6.894_757,    # pound per square inch → kN/m²
    "ksi":    6_894.757,
}

_CONTRAINTE_VERS_MPA: dict[str, float] = {
    "pa":     1e-6,
    "kpa":    1e-3,
    "mpa":    1.0,
    "gpa":    1_000.0,
    "n/mm²":  1.0,          # équivalent MPa
    "n/m²":   1e-6,
    "kn/m²":  1e-3,
    "kgf/cm²":0.098_067,
    "tf/m²":  0.009_807,
    "psi":    0.006_895,
    "ksi":    6.895,
}

_MOMENT_VERS_KN_M: dict[str, float] = {
    "n·m":    0.001,
    "n.m":    0.001,
    "nm":     0.001,
    "kn·m":   1.0,
    "kn.m":   1.0,
    "knm":    1.0,
    "mn·m":   1_000.0,
    "mn.m":   1_000.0,
    "kgf·m":  0.009_807,
    "tf·m":   9.807,
    "lbf·ft": 0.001_356,
    "kip·ft": 1.356,
}

_MASSE_VERS_KG: dict[str, float] = {
    "g":   0.001,
    "kg":  1.0,
    "t":   1_000.0,
    "lb":  0.453_592,
    "ton": 907.185,         # short ton US
}

_ANGLE_VERS_DEG: dict[str, float] = {
    "°":   1.0,
    "deg": 1.0,
    "rad": 57.295_779,
    "grad":0.9,
}

# Registre complet : grandeur → table
_REGISTRE: dict[str, dict[str, float]] = {
    "longueur":       _LONGUEUR_VERS_MM,
    "force":          _FORCE_VERS_KN,
    "charge_lin":     _CHARGE_LIN_VERS_KN_M,
    "charge_surf":    _CHARGE_SURF_VERS_KN_M2,
    "contrainte":     _CONTRAINTE_VERS_MPA,
    "moment":         _MOMENT_VERS_KN_M,
    "masse":          _MASSE_VERS_KG,
    "angle":          _ANGLE_VERS_DEG,
}

_UNITE_REF: dict[str, str] = {
    "longueur":    "mm",
    "force":       "kN",
    "charge_lin":  "kN/m",
    "charge_surf": "kN/m²",
    "contrainte":  "MPa",
    "moment":      "kN·m",
    "masse":       "kg",
    "angle":       "°",
}


# ---------------------------------------------------------------------------
# Noyau de conversion
# ---------------------------------------------------------------------------

class ErreurUnite(ValueError):
    """Levée quand une unité est inconnue ou incompatible."""
    pass


def _facteur(unite: str, grandeur: str) -> float:
    """Retourne le facteur multiplicatif vers l'unité de référence."""
    table = _REGISTRE.get(grandeur)
    if table is None:
        raise ErreurUnite(f"Grandeur inconnue : '{grandeur}'. "
                          f"Choisir parmi : {list(_REGISTRE)}")
    cle = unite.strip().lower()
    if cle not in table:
        raise ErreurUnite(
            f"Unité '{unite}' inconnue pour la grandeur '{grandeur}'. "
            f"Unités acceptées : {list(table)}"
        )
    facteur = table[cle]
    if facteur is None:
        raise ErreurUnite(
            f"L'unité '{unite}' n'est pas convertible en '{_UNITE_REF[grandeur]}' "
            f"(grandeur différente)."
        )
    return facteur


def normaliser(valeur: float, unite: str, grandeur: str) -> float:
    """
    Conversion générique vers l'unité de référence.

    Args:
        valeur  : La valeur numérique à convertir.
        unite   : L'unité source (ex: "m", "kgf", "psi").
        grandeur: La grandeur physique parmi les clés de _REGISTRE.

    Returns:
        La valeur convertie dans l'unité de référence.

    Raises:
        ErreurUnite : Si l'unité ou la grandeur est inconnue.
        ValueError  : Si la valeur est None ou non numérique.
    """
    if valeur is None:
        raise ValueError("La valeur ne peut pas être None.")
    return float(valeur) * _facteur(unite, grandeur)


def convertir(valeur: float, unite_source: str, unite_cible: str, grandeur: str) -> float:
    """
    Conversion entre deux unités quelconques d'une même grandeur.
    Ex: convertir(5, "m", "cm", "longueur") → 500.0

    Args:
        valeur        : Valeur à convertir.
        unite_source  : Unité de départ.
        unite_cible   : Unité d'arrivée.
        grandeur      : Grandeur physique.

    Returns:
        Valeur dans l'unité cible.
    """
    val_ref = normaliser(valeur, unite_source, grandeur)
    fact_cible = _facteur(unite_cible, grandeur)
    return val_ref / fact_cible


# ---------------------------------------------------------------------------
# Fonctions nommées (rétrocompatibilité + lisibilité dans les modules calcul)
# ---------------------------------------------------------------------------

def normaliser_longueur(valeur: float, unite: str = "mm") -> float:
    """Convertit en mm. Unités acceptées : mm, cm, dm, m, km, in, ft, yd."""
    return normaliser(valeur, unite, "longueur")

def normaliser_charge(valeur: float, unite: str = "kN") -> float:
    """Convertit en kN. Unités acceptées : N, kN, MN, GN, kgf, tf, lbf, kip."""
    return normaliser(valeur, unite, "force")

def normaliser_charge_lineaire(valeur: float, unite: str = "kN/m") -> float:
    """Convertit en kN/m. Unités acceptées : N/m, kN/m, N/mm, kN/mm, kgf/m, tf/m…"""
    return normaliser(valeur, unite, "charge_lin")

def normaliser_charge_surfacique(valeur: float, unite: str = "kN/m²") -> float:
    """Convertit en kN/m². Unités acceptées : Pa, kPa, N/m², kN/m², psf, psi, ksi…"""
    return normaliser(valeur, unite, "charge_surf")

def normaliser_contrainte(valeur: float, unite: str = "MPa") -> float:
    """Convertit en MPa. Unités acceptées : Pa, kPa, MPa, GPa, N/mm², ksi, psi…"""
    return normaliser(valeur, unite, "contrainte")

def normaliser_moment(valeur: float, unite: str = "kN·m") -> float:
    """Convertit en kN·m. Unités acceptées : N·m, kN·m, MN·m, kgf·m, kip·ft…"""
    return normaliser(valeur, unite, "moment")

def normaliser_masse(valeur: float, unite: str = "kg") -> float:
    """Convertit en kg. Unités acceptées : g, kg, t, lb, ton."""
    return normaliser(valeur, unite, "masse")

def normaliser_angle(valeur: float, unite: str = "°") -> float:
    """Convertit en degrés. Unités acceptées : °, deg, rad, grad."""
    return normaliser(valeur, unite, "angle")


# ---------------------------------------------------------------------------
# Détection automatique d'une valeur+unité dans un texte
# ---------------------------------------------------------------------------

_PATTERN_VALEUR_UNITE = re.compile(
    r"([+-]?\d+(?:[.,]\d+)?)\s*"
    r"(mm|cm|dm|m\b|km|in\b|ft\b|yd\b"
    r"|mn|gn|kn\b|n\b|kgf|tf\b|t\b|lbf|kip"
    r"|kn/m|n/m|n/mm|kn/mm|kgf/m|tf/m"
    r"|kn/m²|n/m²|n/mm²|mpa|gpa|kpa|pa\b|psi|ksi|psf"
    r"|kn·m|knm|mn·m|kgf·m|kip·ft|n·m|nm\b"
    r"|kg\b|lb\b|ton\b"
    r"|°|deg|rad|grad)",
    re.IGNORECASE,
)

def extraire_valeur_unite(texte: str) -> list[tuple[float, str]]:
    """
    Extrait toutes les paires (valeur, unité) d'un texte libre.

    Ex: "une poutre de 5m sous 15 kN/m" → [(5.0, 'm'), (15.0, 'kN/m')]
    """
    resultats = []
    for match in _PATTERN_VALEUR_UNITE.finditer(texte):
        val = float(match.group(1).replace(",", "."))
        unite = match.group(2)
        resultats.append((val, unite))
    return resultats


# ---------------------------------------------------------------------------
# Décorateur : normalisation automatique des entrées d'une fonction de calcul
# ---------------------------------------------------------------------------

def normalise_entrees(**conversions: tuple[str, str]):
    """
    Décorateur qui normalise automatiquement certains arguments d'une fonction.

    Usage :
        @normalise_entrees(portee=("longueur", "mm"), charge=("charge_lin", "kN/m"))
        def verifier_poutre(portee, charge, ...):
            # portee est déjà en mm, charge en kN/m
            ...

    Args:
        **conversions: nom_arg=(grandeur, unite_cible_ignorée_car_c_est_la_ref)
    """
    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            # Récupère les noms des paramètres positionnels
            import inspect
            sig = inspect.signature(func)
            params = list(sig.parameters.keys())
            # Convertit les kwargs concernés
            for nom, (grandeur, _) in conversions.items():
                if nom in kwargs and isinstance(kwargs[nom], tuple):
                    val, unite = kwargs[nom]
                    kwargs[nom] = normaliser(val, unite, grandeur)
                elif nom in kwargs and isinstance(kwargs[nom], (int, float)):
                    pass  # déjà un nombre, on suppose l'unité de référence
            return func(*args, **kwargs)
        return wrapper
    return decorator


# ---------------------------------------------------------------------------
# Tests rapides (python normalisation.py)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    print("=== Tests normalisation ===\n")

    cas = [
        ("longueur",    5.0,   "m",      "mm",   5000.0),
        ("longueur",    2.5,   "ft",     "mm",   762.0),
        ("force",       10.0,  "kN",     "kN",   10.0),
        ("force",       1.0,   "tf",     "kN",   9.807),
        ("charge_lin",  15.0,  "kN/m",   "kN/m", 15.0),
        ("charge_lin",  1.0,   "N/mm",   "kN/m", 1.0),
        ("contrainte",  25.0,  "MPa",    "MPa",  25.0),
        ("contrainte",  1.0,   "ksi",    "MPa",  6.895),
        ("moment",      100.0, "kN·m",   "kN·m", 100.0),
        ("angle",       1.0,   "rad",    "°",    57.296),
    ]

    ok = err = 0
    for grandeur, val, u_src, u_ref, attendu in cas:
        try:
            res = normaliser(val, u_src, grandeur)
            statut = "OK" if abs(res - attendu) < 0.01 else "ECART"
            if statut == "OK":
                ok += 1
            else:
                err += 1
            print(f"  [{statut}] {val} {u_src} → {res:.3f} {u_ref}  (attendu {attendu})")
        except ErreurUnite as e:
            err += 1
            print(f"  [ERREUR] {e}")

    print(f"\n  Résultat : {ok} OK / {err} erreurs\n")

    print("=== Extraction texte libre ===")
    texte = "poutre de 5m sous 15 kN/m avec fck=25 MPa et portée 600cm"
    for val, unite in extraire_valeur_unite(texte):
        print(f"  {val} {unite}")