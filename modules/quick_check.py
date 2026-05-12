"""
modules/quick_check.py — Projet Compagnon
Pré-dimensionnement express — une valeur clé → section + ferraillage estimés.

Enrichissements v2 :
  - Cohérence avec poutre/dalle/poteau/semelle v2 (clés imbriquées)
  - Unités flexibles (m, mm, kN, kN/m, kN/m²)
  - Affichage terminal soigné avec encadré
  - quick_check() : détection améliorée (regex robuste)
  - Nouveau : quick_all(portee, charge, etages) — aperçu projet complet
  - Cohérence avec logger.py
"""

from __future__ import annotations
import json
import re
from pathlib import Path

from utils.logger import log

# ---------------------------------------------------------------------------
# Chargement matériaux
# ---------------------------------------------------------------------------
_DATA_DIR      = Path(__file__).resolve().parent.parent / "data"
MATERIAUX_PATH = _DATA_DIR / "materiaux.json"

with open(MATERIAUX_PATH, encoding="utf-8") as f:
    MATERIAUX = json.load(f)

# ---------------------------------------------------------------------------
# Arrondi aux dimensions constructives
# ---------------------------------------------------------------------------
def _arrondi(valeur: float, pas: int = 50, minimum: int = 0) -> int:
    return max(minimum, round(valeur / pas) * pas)

# ---------------------------------------------------------------------------
# Accès sécurisé aux résultats v2
# ---------------------------------------------------------------------------
def _v(d, *keys, df="N/A"):
    for k in keys:
        if not isinstance(d, dict):
            return df
        d = d.get(k, df)
    return d

# ---------------------------------------------------------------------------
# Affichage terminal
# ---------------------------------------------------------------------------
def _afficher(titre: str, lignes: list[tuple[str, str]]) -> None:
    print(f"\n{'─'*52}")
    print(f"  ⚡ QUICK CHECK — {titre.upper()}")
    print(f"{'─'*52}")
    for label, valeur in lignes:
        if label == "---":
            print(f"  {'·'*46}")
        else:
            print(f"  {label:<26} {valeur}")
    print(f"{'─'*52}")
    print("  ⚠️  Pré-dimensionnement indicatif — vérification complète requise\n")

# ---------------------------------------------------------------------------
# POUTRE
# ---------------------------------------------------------------------------
def quick_poutre(portee_m: float, charge_kN_m: float | None = None, beton: str = "C25/30") -> dict:
    """
    Pré-dimensionnement express d'une poutre BA.

    Args:
        portee_m    : Portée en mètres.
        charge_kN_m : Charge linéique (kN/m) — 25 kN/m par défaut (bureau).
        beton       : Classe de béton.
    """
    from modules.calculs.poutre import calculer_poutre

    if charge_kN_m is None:
        charge_kN_m = 25.0

    L_mm = portee_m * 1000
    h    = _arrondi(L_mm / 12, 50, 300)   # h ≈ L/12
    b    = _arrondi(h / 2,     50, 200)    # b ≈ h/2

    Med  = round(1.35 * charge_kN_m * portee_m**2 / 8, 1)

    r = calculer_poutre(
        L=L_mm, b=b, q=charge_kN_m, beton=beton,
        L_unite="mm", b_unite="mm", q_unite="kN/m",
    )

    ferraillage = _v(r, "armatures_longitudinales", "choix", "notation") or _v(r, "choix_barres")
    cadres      = _v(r, "armatures_transversales", "notation")
    verdict     = r.get("verdict", "N/A")
    mu          = _v(r, "verifications", "ELU_flexion", "mu")

    resultat = {
        "type":             "Poutre BA",
        "portee":           f"{portee_m} m",
        "charge":           f"{charge_kN_m} kN/m",
        "section_estimee":  f"{b} × {h} mm",
        "moment_ELU":       f"{Med} kN·m",
        "mu":               mu,
        "ferraillage":      ferraillage,
        "cadres":           cadres,
        "beton":            beton,
        "verdict":          verdict,
        "detail":           f"h ≈ L/12 = {L_mm:.0f}/12 ≈ {h} mm | b ≈ h/2 ≈ {b} mm",
    }

    _afficher("Poutre BA", [
        ("Portée",          f"{portee_m} m"),
        ("Charge",          f"{charge_kN_m} kN/m"),
        ("---",             ""),
        ("Section estimée", f"{b} × {h} mm"),
        ("Moment ELU",      f"{Med} kN·m"),
        ("μ",               str(mu)),
        ("Ferraillage",     str(ferraillage)),
        ("Cadres",          str(cadres)),
        ("Béton",           beton),
        ("---",             ""),
        ("Verdict",         verdict),
        ("Règle",           f"h ≈ L/12 | b ≈ h/2"),
    ])

    log("quick_check", f"poutre L={portee_m}m q={charge_kN_m}kN/m", output=verdict)
    return resultat


# ---------------------------------------------------------------------------
# POTEAU
# ---------------------------------------------------------------------------
def quick_poteau(charge_kN: float, hauteur_m: float = 3.0, beton: str = "C25/30") -> dict:
    """
    Pré-dimensionnement express d'un poteau BA.

    Args:
        charge_kN : Effort normal ELU (kN).
        hauteur_m : Hauteur d'étage (m) — pour le flambement.
        beton     : Classe de béton.
    """
    from modules.calculs.poteau import calculer_poteau

    # Règle empirique : section ≈ Nu / 10 cm²
    section_cm2 = charge_kN / 10
    cote = _arrondi((section_cm2**0.5) * 10, 50, 200)

    r = calculer_poteau(
        Nu=charge_kN, b=cote, h=cote, beton=beton,
        Nu_unite="kN", b_unite="mm", h_unite="mm",
        l0=hauteur_m * 1000, l0_unite="mm",
    )

    ferraillage = _v(r, "armatures_longitudinales", "choix", "notation") or _v(r, "choix_barres")
    cadres      = _v(r, "armatures_transversales", "notation")
    lam         = _v(r, "verifications", "ELU_flambement", "lambda")
    lam_lim     = _v(r, "verifications", "ELU_flambement", "lambda_lim")
    verdict     = r.get("verdict", "N/A")
    Nrd         = _v(r, "verifications", "ELU_compression", "Nrd_total_kN")

    resultat = {
        "type":            "Poteau BA",
        "charge":          f"{charge_kN} kN",
        "hauteur":         f"{hauteur_m} m",
        "section_estimee": f"{cote} × {cote} mm",
        "ferraillage":     ferraillage,
        "cadres":          cadres,
        "lambda":          lam,
        "lambda_lim":      lam_lim,
        "Nrd_kN":          Nrd,
        "beton":           beton,
        "verdict":         verdict,
        "detail":          f"Section ≈ Nu/10 = {charge_kN}/10 = {section_cm2:.0f} cm² → côté {cote} mm",
    }

    _afficher("Poteau BA", [
        ("Charge Nu",       f"{charge_kN} kN"),
        ("Hauteur étage",   f"{hauteur_m} m"),
        ("---",             ""),
        ("Section estimée", f"{cote} × {cote} mm"),
        ("Nrd total",       f"{Nrd} kN"),
        ("Élancement λ",    f"{lam} (lim {lam_lim})"),
        ("Ferraillage",     str(ferraillage)),
        ("Cadres",          str(cadres)),
        ("Béton",           beton),
        ("---",             ""),
        ("Verdict",         verdict),
        ("Règle",           f"côté ≈ √(Nu/10) × 10 mm"),
    ])

    log("quick_check", f"poteau Nu={charge_kN}kN h={hauteur_m}m", output=verdict)
    return resultat


# ---------------------------------------------------------------------------
# DALLE
# ---------------------------------------------------------------------------
def quick_dalle(portee_m: float, usage: str = "bureau", beton: str = "C25/30") -> dict:
    """
    Pré-dimensionnement express d'une dalle pleine.

    Args:
        portee_m : Petite portée en mètres.
        usage    : "bureau" | "habitation" | "parking".
        beton    : Classe de béton.
    """
    from modules.calculs.dalle import calculer_dalle

    L_mm = portee_m * 1000
    h    = _arrondi(max(120, L_mm / 25), 10, 120)

    CHARGES = {"bureau": 5.0, "habitation": 4.0, "parking": 8.0, "toiture": 3.0}
    q = CHARGES.get(usage, 5.0)

    r = calculer_dalle(
        Lx=L_mm, Ly=L_mm * 1.25, q=q, beton=beton,
        Lx_unite="mm", Ly_unite="mm", q_unite="kN/m²",
    )

    choix_x = _v(r, "choix_treillis_x", "notation") or _v(r, "choix_treillis")
    choix_y = _v(r, "choix_treillis_y", "notation")
    Asx     = _v(r, "Asx_mm2_m")
    Mx      = _v(r, "Mx_kN_m")
    verdict = r.get("verdict", "N/A")

    resultat = {
        "type":               "Dalle pleine",
        "portee":             f"{portee_m} m",
        "usage":              usage,
        "charge":             f"{q} kN/m²",
        "epaisseur_estimee":  f"{h} mm",
        "Mx":                 Mx,
        "Asx_mm2_m":          Asx,
        "treillis_x":         choix_x,
        "treillis_y":         choix_y,
        "beton":              beton,
        "verdict":            verdict,
        "detail":             f"h ≈ max(120, L/25) = max(120, {L_mm:.0f}/25) = {h} mm",
    }

    _afficher("Dalle pleine", [
        ("Portée Lx",         f"{portee_m} m"),
        ("Usage",             usage),
        ("Charge q",          f"{q} kN/m²"),
        ("---",               ""),
        ("Épaisseur estimée", f"{h} mm"),
        ("Moment Mx",         f"{Mx} kN·m/m"),
        ("Asx fourni",        f"{Asx} mm²/m"),
        ("Treillis X",        str(choix_x)),
        ("Treillis Y",        str(choix_y)),
        ("Béton",             beton),
        ("---",               ""),
        ("Verdict",           verdict),
        ("Règle",             "h ≈ max(120mm ; L/25)"),
    ])

    log("quick_check", f"dalle L={portee_m}m usage={usage}", output=verdict)
    return resultat


# ---------------------------------------------------------------------------
# SEMELLE
# ---------------------------------------------------------------------------
def quick_semelle(charge_kN: float, contrainte_sol: float = 150, beton: str = "C25/30") -> dict:
    """
    Pré-dimensionnement express d'une semelle isolée.

    Args:
        charge_kN      : Charge ELU (kN).
        contrainte_sol : Contrainte admissible sol (kPa).
        beton          : Classe de béton.
    """
    from modules.calculs.semelle import calculer_semelle

    surface = charge_kN / contrainte_sol
    cote    = _arrondi((surface**0.5) * 1000, 50, 600)
    h       = _arrondi(max(300, (cote - 200) / 4), 50, 300)

    r = calculer_semelle(
        Nu=charge_kN, q_sol=contrainte_sol, a=200,
        beton=beton, Nu_unite="kN", a_unite="mm",
    )

    choix   = _v(r, "armatures", "sens_x", "notation")
    As_x    = _v(r, "armatures", "sens_x", "As_fourni_mm2_m")
    cote_r  = _v(r, "cote_semelle_mm") or cote
    h_r     = _v(r, "hauteur_mm") or h
    verdict = r.get("verdict", "N/A")
    sig_sol = _v(r, "verifications", "ELU_sol", "sigma_sol_kPa")

    resultat = {
        "type":            "Semelle isolée",
        "charge":          f"{charge_kN} kN",
        "sol":             f"{contrainte_sol} kPa",
        "section_estimee": f"{cote_r} × {cote_r} mm",
        "hauteur":         f"{h_r} mm",
        "sigma_sol":       sig_sol,
        "ferraillage":     choix,
        "As_x_mm2_m":      As_x,
        "beton":           beton,
        "verdict":         verdict,
        "detail":          f"S = {charge_kN}/{contrainte_sol} = {surface:.2f} m² → côté {cote_r} mm",
    }

    _afficher("Semelle isolée", [
        ("Charge Nu",       f"{charge_kN} kN"),
        ("Sol admissible",  f"{contrainte_sol} kPa"),
        ("---",             ""),
        ("Côté semelle",    f"{cote_r} mm"),
        ("Hauteur",         f"{h_r} mm"),
        ("σ sol",           f"{sig_sol} kPa"),
        ("Ferraillage x",   str(choix)),
        ("As x",            f"{As_x} mm²/m"),
        ("Béton",           beton),
        ("---",             ""),
        ("Verdict",         verdict),
        ("Règle",           f"côté ≈ √(Nu/q_sol) | h ≈ max(300mm ; débord/2)"),
    ])

    log("quick_check", f"semelle Nu={charge_kN}kN sol={contrainte_sol}kPa", output=verdict)
    return resultat


# ---------------------------------------------------------------------------
# APERÇU PROJET COMPLET
# ---------------------------------------------------------------------------
def quick_all(portee_m: float, charge_kN_m: float = 20.0,
              nb_etages: int = 2, contrainte_sol: float = 150,
              beton: str = "C25/30") -> dict:
    """
    Aperçu express de tous les éléments d'un projet.
    Enchaîne les 4 quick checks avec une descente de charges simplifiée.
    """
    print(f"\n{'═'*52}")
    print(f"  ⚡ QUICK ALL — Aperçu projet {portee_m}m × {nb_etages} étage(s)")
    print(f"{'═'*52}\n")

    # Dalle
    dalle = quick_dalle(portee_m, beton=beton)

    # Poutre
    poutre = quick_poutre(portee_m, charge_kN_m, beton=beton)

    # Charge poteau = 2 réactions × nb étages (simplifié)
    R_kN    = charge_kN_m * portee_m / 2
    Nu_col  = R_kN * 2 * nb_etages
    poteau  = quick_poteau(Nu_col, beton=beton)

    # Semelle
    semelle = quick_semelle(Nu_col, contrainte_sol, beton=beton)

    print(f"\n{'═'*52}")
    print(f"  RÉCAPITULATIF RAPIDE")
    print(f"{'─'*52}")
    print(f"  Dalle   : {dalle['epaisseur_estimee']} | {dalle['verdict']}")
    print(f"  Poutre  : {poutre['section_estimee']} | {poutre['verdict']}")
    print(f"  Poteau  : {poteau['section_estimee']} | {poteau['verdict']}")
    print(f"  Semelle : {semelle['section_estimee']} | {semelle['verdict']}")
    print(f"{'═'*52}\n")

    return {"dalle": dalle, "poutre": poutre, "poteau": poteau, "semelle": semelle}


# ---------------------------------------------------------------------------
# Détection depuis message texte libre
# ---------------------------------------------------------------------------
def quick_check(message: str) -> dict | None:
    """
    Analyse un message et lance le bon quick check.
    Syntaxe souple — extrait portée, charge, usage depuis le texte.
    """
    msg = message.lower()

    def _extraire_float(pattern: str, texte: str, defaut: float | None = None) -> float | None:
        m = re.search(pattern, texte, re.IGNORECASE)
        if m:
            return float(m.group(1))
        return defaut

    # Portée en mètres
    portee  = _extraire_float(r'(\d+\.?\d*)\s*m(?:etre|ètres?|etres?|m)?', msg)
    # Charge linéique
    charge  = _extraire_float(r'(\d+\.?\d*)\s*kn[/\s]?m(?!\²)', msg)
    # Effort normal kN
    effort  = _extraire_float(r'(\d+\.?\d*)\s*kn\b', msg)
    # Contrainte sol kPa
    sol     = _extraire_float(r'(\d+\.?\d*)\s*kpa', msg, defaut=150)
    # Hauteur étage
    hauteur = _extraire_float(r'h(?:auteur)?\s*=?\s*(\d+\.?\d*)\s*m', msg, defaut=3.0)

    # Usage dalle
    usage = "bureau"
    for u in ("habitation", "parking", "toiture"):
        if u in msg:
            usage = u
            break

    if "poutre" in msg and portee:
        return quick_poutre(portee, charge)

    if "poteau" in msg and effort:
        return quick_poteau(effort, hauteur)

    if "dalle" in msg and portee:
        return quick_dalle(portee, usage)

    if "semelle" in msg and effort:
        return quick_semelle(effort, sol)

    if "all" in msg or "projet" in msg:
        if portee:
            return quick_all(portee, charge or 20.0)

    return None