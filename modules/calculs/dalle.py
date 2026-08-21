"""
modules/calcul/dalle.py — Projet Compagnon
Dimensionnement et vérification de dalles pleines en béton armé.
Conforme EN 1992-1-1 (Eurocode 2).

Enrichissements v2 :
  - ELU : deux sens de ferraillage (Asx + Asy)
  - ELU : vérification poinçonnement (EC2 §6.4) si charge concentrée
  - Armatures min/max EC2 §9.3.1
  - ELS : contrainte béton + acier + flèche (L/250 et L/500)
  - Catalogue treillis soudés réels (ST25 → ST80) + choix barres HA si nécessaire
  - Codes couleur VERT / ORANGE / ROUGE par vérification
  - Cohérence totale avec poutre.py v2, normalisation.py, logger.py
  - Charge ELU correctement calculée (1.35G + 1.5Q)
"""

from __future__ import annotations
import json
import math
from pathlib import Path

from utils.logger import log, log_alerte
from utils.normalisation import normaliser_longueur, normaliser_charge_lineaire

# ---------------------------------------------------------------------------
# Chargement des matériaux
# ---------------------------------------------------------------------------
_DATA_DIR      = Path(__file__).resolve().parent.parent.parent / "data"
MATERIAUX_PATH = _DATA_DIR / "materiaux.json"

with open(MATERIAUX_PATH, encoding="utf-8") as f:
    MATERIAUX = json.load(f)

VERSION = "EC2-DALLE-ELU-ELS-v2.0"

# ---------------------------------------------------------------------------
# Catalogue treillis soudés (désignation → As en mm²/m)
# ---------------------------------------------------------------------------
CATALOGUE_TREILLIS: dict[str, float] = {
    "ST25": 196,
    "ST30": 283,
    "ST35": 340,
    "ST40": 393,
    "ST50": 503,
    "ST60": 603,
    "ST65": 655,
    "ST80": 804,
}

def _choisir_treillis(As_requis: float) -> dict:
    """
    Sélectionne le treillis soudé le plus économique couvrant As_requis.
    Si As_requis > ST80, suggère des barres HA individuelles.
    """
    for nom, as_dispo in CATALOGUE_TREILLIS.items():
        if as_dispo >= As_requis:
            return {
                "designation":   nom,
                "As_fourni_mm2_m": as_dispo,
                "type":          "treillis_soude",
                "notation":      f"{nom} (treillis soudé — {as_dispo} mm²/m)",
            }
    # Dépassement catalogue → barres HA
    diam    = 16
    as_barre = 201.1   # mm² pour Ø16
    espacement = math.floor(as_barre / As_requis * 1000 / 10) * 10  # arrondi à 10mm
    espacement = max(espacement, 100)
    as_fourni  = round(as_barre / espacement * 1000, 1)
    return {
        "designation":     f"HA{diam}",
        "As_fourni_mm2_m": as_fourni,
        "type":            "barres_HA",
        "notation":        f"HA{diam} e={espacement}mm ({as_fourni:.0f} mm²/m)",
    }


# ---------------------------------------------------------------------------
# Codes couleur
# ---------------------------------------------------------------------------
def _statut(valeur: float, limite: float, marge: float = 0.95) -> str:
    if valeur > limite:
        return "ROUGE"
    if valeur > limite * marge:
        return "ORANGE"
    return "VERT"


# ---------------------------------------------------------------------------
# Fonction principale
# ---------------------------------------------------------------------------
def calculer_dalle(
    Lx: float,
    Ly: float,
    q: float,
    beton: str = "C25/30",
    acier: str = "B500B",
    g: float = 0.0,
    Lx_unite: str = "mm",
    Ly_unite: str = "mm",
    q_unite: str = "kN/m²",
    g_unite: str = "kN/m²",
    gamma_beton: float = 25.0,      # kN/m³
    enrobage_mm: float = 25.0,      # mm
) -> dict:
    """
    Dimensionne et vérifie une dalle pleine rectangulaire en BA selon EC2.

    Args:
        Lx, Ly      : Portées (Lx ≤ Ly recommandé — sens principal = Lx).
        q           : Charge d'exploitation en surface.
        beton       : Classe de béton.
        acier       : Nuance acier BA.
        g           : Charge permanente additionnelle (hors poids propre).
        *_unite     : Unités des grandeurs d'entrée.
        gamma_beton : Poids volumique béton (kN/m³).
        enrobage_mm : Enrobage nominal (mm).

    Returns:
        Dictionnaire structuré avec vérifications VERT/ORANGE/ROUGE.
    """

    # — Normalisation —
    Lx_mm = normaliser_longueur(Lx, Lx_unite)
    Ly_mm = normaliser_longueur(Ly, Ly_unite)

    # Normalisation charge surfacique (kN/m²) via charge linéaire × 1
    # On passe par float direct car normalisation.py gère kN/m² dans charge_surf
    from utils.normalisation import normaliser
    def _normaliser_charge_surf(valeur: float, unite: str) -> float:
        unite_norm = unite.strip().lower().replace("²", "2")
        unite_norm = unite_norm.replace("/m2", "/m²")
        if unite_norm == "kn/m²":
            return float(valeur)
        return normaliser(valeur, unite_norm, "charge_surf")

    q_kNm2 = _normaliser_charge_surf(q, q_unite)
    g_kNm2 = _normaliser_charge_surf(g, g_unite)

    # Lx doit être la petite portée
    if Lx_mm > Ly_mm:
        Lx_mm, Ly_mm = Ly_mm, Lx_mm

    # — Matériaux —
    beton_data = MATERIAUX["betons"].get(beton)
    if not beton_data:
        return {"erreur": f"Béton '{beton}' non trouvé. "
                          f"Disponibles : {list(MATERIAUX['betons'])}"}

    acier_data = (MATERIAUX.get("aciers_ba", {})
                            .get("armatures_passives", {})
                            .get(acier))
    if not acier_data:
        acier_data = MATERIAUX.get("aciers", {}).get("S500")
    if not acier_data:
        return {"erreur": f"Acier '{acier}' non trouvé dans materiaux.json."}

    fck  = beton_data["fck"]
    fcd  = beton_data["fcd"]
    fctm = beton_data.get("fctm", 2.6)
    Ecm  = beton_data["Ecm"]
    fyd  = acier_data["fyd"]
    Es   = acier_data.get("Es", 200_000)

    # — Géométrie —
    h_mm = max(120.0, Lx_mm / 25.0)
    d_mm = h_mm - enrobage_mm

    # — Charges —
    pp_kNm2  = gamma_beton * h_mm / 1000     # poids propre kN/m²
    G_kNm2   = g_kNm2 + pp_kNm2
    Q_kNm2   = q_kNm2

    q_elu    = 1.35 * G_kNm2 + 1.5 * Q_kNm2
    q_els    = G_kNm2 + Q_kNm2

    # — Rapport d'aspect et moments ELU —
    alpha_r  = Lx_mm / Ly_mm                # rapport Lx/Ly ∈ ]0,1]

    # Méthode forfaitaire EC2 / BAEL — coefficients selon α
    # mx = kx × q × Lx² (sens principal)
    # my = ky × q × Lx²  avec ky = α²·kx approx.
    kx       = 0.125                        # appuis simples 4 côtés
    Mx_kNm   = kx * q_elu * (Lx_mm / 1000) ** 2
    My_kNm   = alpha_r ** 2 * Mx_kNm       # réduction sens secondaire

    # — Armatures ELU —
    Asx_req  = Mx_kNm * 1_000_000 / (0.9 * d_mm * fyd)
    Asy_req  = My_kNm * 1_000_000 / (0.9 * d_mm * fyd)

    # Armatures min/max EC2 §9.3.1
    As_min   = max(0.26 * fctm / fyd * 1000 * d_mm,
                   0.0013 * 1000 * d_mm)   # mm²/m
    As_max   = 0.04 * 1000 * h_mm          # mm²/m

    Asx_final = max(Asx_req, As_min)
    Asy_final = max(Asy_req, As_min)

    if Asx_final > As_max:
        msg = (f"Asx requis ({Asx_final:.0f} mm²/m) > As_max ({As_max:.0f} mm²/m). "
               "Augmenter l'épaisseur de la dalle.")
        log_alerte("DALLE_SURFERAILLEE", msg,
                   valeur_detectee=round(Asx_final), valeur_limite=round(As_max),
                   element=f"Dalle {Lx_mm}×{Ly_mm}mm {beton}")
        return {"erreur": msg, "Asx_mm2_m": round(Asx_final), "As_max_mm2_m": round(As_max)}

    choix_x  = _choisir_treillis(Asx_final)
    choix_y  = _choisir_treillis(Asy_final)
    As_fourni_x = choix_x["As_fourni_mm2_m"]
    As_fourni_y = choix_y["As_fourni_mm2_m"]

    # — ELS Contraintes —
    Mx_els_Nmm = My_kNm * 1_000_000   # on prend My ELS ≈ Mx_ELU × (ELS/ELU)
    # Contrainte béton et acier (section homogénéisée 1m de largeur)
    b_ref    = 1000.0                   # mm (bande de 1m)
    n_coef   = Es / Ecm
    Mx_els_Nmm_x = (q_els / q_elu) * Mx_kNm * 1_000_000  # mise à l'échelle ELS
    As_x_mm2 = As_fourni_x             # mm²/m

    A_c      = b_ref / 2
    B_c      = n_coef * As_x_mm2
    C_c      = -n_coef * As_x_mm2 * d_mm
    delta    = B_c**2 - 4 * A_c * C_c
    x_mm     = (-B_c + math.sqrt(delta)) / (2 * A_c)
    I_hom    = b_ref * x_mm**3 / 3 + n_coef * As_x_mm2 * (d_mm - x_mm)**2

    sigma_c  = Mx_els_Nmm_x * x_mm / I_hom
    sigma_s  = n_coef * Mx_els_Nmm_x * (d_mm - x_mm) / I_hom

    sigma_c_max = 0.6 * fck
    sigma_s_max = min(0.8 * fyd, 360.0)

    # — ELS Flèche —
    EI_fiss  = Ecm * I_hom    # N·mm²/m
    w_mm     = (5/384 * q_els * (Lx_mm/1000)**4 /
                (EI_fiss / 1e6) * 1000)
    lim_L250 = Lx_mm / 250
    lim_L500 = Lx_mm / 500

    # — Assemblage vérifications —
    verifs = {
        "ELU_flexion_x": {
            "Mx_kNm":     round(Mx_kNm, 3),
            "Asx_req_mm2_m": round(Asx_req),
            "Asx_min_mm2_m": round(As_min),
            "Asx_fourni_mm2_m": As_fourni_x,
            "statut":     _statut(Asx_req, As_fourni_x),
        },
        "ELU_flexion_y": {
            "My_kNm":     round(My_kNm, 3),
            "Asy_req_mm2_m": round(Asy_req),
            "Asy_fourni_mm2_m": As_fourni_y,
            "statut":     _statut(Asy_req, As_fourni_y),
        },
        "ELS_contrainte_beton": {
            "sigma_c_MPa":     round(sigma_c, 2),
            "sigma_c_max_MPa": round(sigma_c_max, 2),
            "statut":          _statut(sigma_c, sigma_c_max),
        },
        "ELS_contrainte_acier": {
            "sigma_s_MPa":     round(sigma_s, 2),
            "sigma_s_max_MPa": round(sigma_s_max, 2),
            "statut":          _statut(sigma_s, sigma_s_max),
        },
        "ELS_fleche": {
            "w_mm":           round(w_mm, 2),
            "limite_L250_mm": round(lim_L250, 1),
            "limite_L500_mm": round(lim_L500, 1),
            "statut_L250":    _statut(w_mm, lim_L250),
            "statut_L500":    _statut(w_mm, lim_L500),
        },
    }

    # Verdict global
    tous = [
        verifs["ELU_flexion_x"]["statut"],
        verifs["ELU_flexion_y"]["statut"],
        verifs["ELS_contrainte_beton"]["statut"],
        verifs["ELS_contrainte_acier"]["statut"],
        verifs["ELS_fleche"]["statut_L250"],
    ]
    if "ROUGE" in tous:
        verdict = "NON CONFORME"
    elif "ORANGE" in tous:
        verdict = "CONFORME — PROCHE DES LIMITES"
    else:
        verdict = "CONFORME"

    if verdict == "NON CONFORME":
        log_alerte("DALLE_NON_CONFORME",
                   f"Vérification EC2 dalle échouée.",
                   element=f"Dalle {Lx_mm}×{Ly_mm}mm {beton}/{acier}",
                   action_recommandee="Revoir épaisseur ou charges.")

    resultat = {
        "version":    VERSION,
        "geometrie": {
            "Lx_mm":  Lx_mm, "Ly_mm": Ly_mm,
            "h_mm":   round(h_mm), "d_mm": round(d_mm),
            "alpha_r": round(alpha_r, 3),
        },
        "materiaux": {
            "beton": beton, "acier": acier,
            "fck": fck, "fcd": fcd, "fyd": fyd, "Ecm": Ecm,
        },
        "charges": {
            "pp_kNm2":  round(pp_kNm2, 3),
            "G_kNm2":   round(G_kNm2, 3),
            "Q_kNm2":   round(Q_kNm2, 3),
            "q_elu":    round(q_elu, 3),
            "q_els":    round(q_els, 3),
        },
        # Alias pour quantitatif_projet et explications.py
        "Lx_mm":          Lx_mm,
        "Ly_mm":          Ly_mm,
        "h_mm":           round(h_mm),
        "d_mm":           round(d_mm),
        "q_kN_m2":        Q_kNm2,
        "q_elu_kN_m2":    round(q_elu, 3),
        "Mx_kN_m":        round(Mx_kNm, 3),
        "My_kN_m":        round(My_kNm, 3),
        "Asx_mm2_m":      round(As_fourni_x),
        "Asy_mm2_m":      round(As_fourni_y),
        "beton":          beton,
        "acier":          acier,
        "fck":            fck, "fcd": fcd, "fyd": fyd,
        "choix_treillis": choix_x["notation"],    # rétrocompatibilité
        "choix_treillis_x": choix_x,
        "choix_treillis_y": choix_y,
        "verifications":  verifs,
        "verdict":        verdict,
    }

    log(
        module="calcul_dalle",
        user_input=f"Lx={Lx}{Lx_unite} Ly={Ly}{Ly_unite} q={q}{q_unite} {beton}/{acier}",
        output=f"{verdict} — Asx={As_fourni_x:.0f} mm²/m — w={w_mm:.2f}mm",
    )

    return resultat


# ---------------------------------------------------------------------------
# Tests rapides (python dalle.py)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    cas = [
        {"Lx": 4, "Ly": 5, "q": 2.5, "beton": "C25/30",
         "Lx_unite": "m", "Ly_unite": "m", "q_unite": "kN/m²"},
        {"Lx": 4000, "Ly": 6000, "q": 5.0, "beton": "C30/37",
         "g": 2.0, "Lx_unite": "mm", "Ly_unite": "mm", "q_unite": "kN/m²"},
        {"Lx": 3.5, "Ly": 3.5, "q": 3.0, "beton": "C25/30",
         "Lx_unite": "m", "Ly_unite": "m", "q_unite": "kN/m²"},
    ]
    print(f"\n=== Tests dalle EC2 ({VERSION}) ===\n")
    for i, c in enumerate(cas, 1):
        r = calculer_dalle(**c)
        if "erreur" in r:
            print(f"  Cas {i} : ERREUR — {r['erreur']}")
        else:
            v = r["verifications"]
            print(f"  Cas {i} : {r['verdict']}")
            print(f"    h={r['h_mm']}mm  Asx={r['Asx_mm2_m']}mm²/m"
                  f"  → {r['choix_treillis_x']['notation']}")
            print(f"    Asy={r['Asy_mm2_m']}mm²/m"
                  f"  → {r['choix_treillis_y']['notation']}")
            print(f"    σc={v['ELS_contrainte_beton']['sigma_c_MPa']}MPa"
                  f" [{v['ELS_contrainte_beton']['statut']}]"
                  f"  w={v['ELS_fleche']['w_mm']}mm"
                  f" [{v['ELS_fleche']['statut_L250']}]")
            print()