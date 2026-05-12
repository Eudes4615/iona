"""
modules/calcul/poteau.py — Projet Compagnon
Dimensionnement et vérification de poteaux en béton armé.
Conforme EN 1992-1-1 (Eurocode 2).

Enrichissements v2 :
  - Flambement EC2 §5.8 : élancement λ, limite λ_lim, moment du 2e ordre
  - Excentricité minimale EC2 §6.1(4) : e_min = max(h/30, 20mm)
  - Armatures min/max EC2 §9.5.2
  - Cadres transversaux : diamètre et espacement selon EC2 §9.5.3
  - ELS : contrainte béton + acier sous charges de service
  - Catalogue barres réel (comme poutre.py v2)
  - Codes couleur VERT / ORANGE / ROUGE
  - Cohérence avec normalisation.py, logger.py
"""

from __future__ import annotations
import json
import math
from pathlib import Path

from utils.logger import log, log_alerte
from utils.normalisation import normaliser_longueur, normaliser_charge

# ---------------------------------------------------------------------------
# Chargement matériaux
# ---------------------------------------------------------------------------
_DATA_DIR      = Path(__file__).resolve().parent.parent.parent / "data"
MATERIAUX_PATH = _DATA_DIR / "materiaux.json"

with open(MATERIAUX_PATH, encoding="utf-8") as f:
    MATERIAUX = json.load(f)

VERSION = "EC2-POTEAU-ELU-ELS-v2.0"

# ---------------------------------------------------------------------------
# Catalogue barres
# ---------------------------------------------------------------------------
BARRES_DISPO: dict[int, float] = {
    8:  50.3,
    10: 78.5,
    12: 113.1,
    14: 153.9,
    16: 201.1,
    20: 314.2,
    25: 490.9,
    32: 804.2,
}

def _choisir_barres_poteau(As_requis: float, n_min: int = 4) -> dict:
    candidats = []
    for diam, as_1 in BARRES_DISPO.items():
        for n in range(n_min, 13, 2):
            if n * as_1 >= As_requis:
                candidats.append((n, diam, round(n * as_1, 1)))
                break
    if not candidats:
        diam, as_1 = 32, 804.2
        n = math.ceil(As_requis / as_1)
        return {"n": n, "diametre_mm": diam,
                "As_fourni_mm2": round(n * as_1, 1),
                "notation": f"{n}HA{diam}"}
    candidats.sort(key=lambda x: x[2])
    n, diam, as_f = candidats[0]
    return {"n": n, "diametre_mm": diam,
            "As_fourni_mm2": as_f,
            "notation": f"{n}HA{diam}"}


def _cadres_transversaux(diam_long: int, b_mm: float) -> dict:
    diam_cadre = max(6, diam_long // 4)
    s_max      = min(20 * diam_long, b_mm, 400)
    s_retenu   = math.floor(s_max / 10) * 10
    return {
        "diametre_mm":   diam_cadre,
        "espacement_mm": s_retenu,
        "notation":      f"Ø{diam_cadre} cadres tous les {s_retenu} mm",
    }


def _statut(valeur: float, limite: float, marge: float = 0.95) -> str:
    if valeur > limite:
        return "ROUGE"
    if valeur > limite * marge:
        return "ORANGE"
    return "VERT"


# ---------------------------------------------------------------------------
# Fonction principale
# ---------------------------------------------------------------------------
def calculer_poteau(
    Nu: float,
    b: float,
    h: float,
    beton: str = "C25/30",
    acier: str = "B500B",
    Nu_unite: str = "kN",
    b_unite: str = "mm",
    h_unite: str = "mm",
    l0: float = 3000.0,
    l0_unite: str = "mm",
    Gs: float = 0.0,
    Qs: float = 0.0,
) -> dict:
    """
    Dimensionne et vérifie un poteau rectangulaire en BA selon EC2.

    Args:
        Nu      : Effort normal de calcul ELU.
        b, h    : Dimensions de la section.
        beton   : Classe de béton.
        acier   : Nuance acier BA.
        l0      : Longueur de flambement.
        Gs, Qs  : Charges de service pour ELS (kN).
    """

    # — Normalisation —
    Nu_kN = normaliser_charge(Nu, Nu_unite)
    b_mm  = normaliser_longueur(b, b_unite)
    h_mm  = normaliser_longueur(h, h_unite)
    l0_mm = normaliser_longueur(l0, l0_unite)

    if b_mm > h_mm:
        b_mm, h_mm = h_mm, b_mm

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

    fck = beton_data["fck"]
    fcd = beton_data["fcd"]
    fyd = acier_data["fyd"]
    Ecm = beton_data["Ecm"]
    Es  = acier_data.get("Es", 200_000)
    Ac  = b_mm * h_mm

    # — Excentricité minimale EC2 §6.1(4) —
    e_min        = max(h_mm / 30, 20.0)
    Med_min_kNm  = Nu_kN * e_min / 1000

    # — Flambement EC2 §5.8 —
    i_rayon      = b_mm / math.sqrt(12)
    lambda_      = l0_mm / i_rayon
    n_rel        = (Nu_kN * 1000) / (Ac * fcd)
    lambda_lim   = 20 * 0.7 * 1.1 / math.sqrt(max(n_rel, 0.01))
    poteau_elance = lambda_ > lambda_lim

    Med_2ordre_kNm = 0.0
    if poteau_elance:
        nu_d    = n_rel
        n_bal   = 0.4
        Kr      = min((1 - nu_d) / (1 - n_bal), 1.0) if nu_d < 1 else 0.0
        phi_ef  = 1.5
        K_phi   = max(1 + phi_ef * 0.35 + fck/200 - lambda_/150, 1.0)
        eps_yd  = fyd / Es
        r_inv   = Kr * K_phi * eps_yd / (0.45 * (h_mm - 60))
        e2_mm   = r_inv * l0_mm**2 / 10
        Med_2ordre_kNm = Nu_kN * e2_mm / 1000

    Med_total_kNm = max(Med_min_kNm, Med_2ordre_kNm)

    # — Résistance béton seul —
    Nrd_beton_kN = Ac * fcd / 1000

    # — Armatures longitudinales —
    if Nu_kN <= Nrd_beton_kN and Med_total_kNm < 0.01:
        As_comp = 0.0
    else:
        As_N    = max(0.0, (Nu_kN * 1000 - Ac * fcd) / fyd)
        z_mm    = 0.8 * h_mm
        As_M    = Med_total_kNm * 1_000_000 / (z_mm * fyd) if Med_total_kNm > 0 else 0.0
        As_comp = max(As_N, As_M)

    As_min   = max(0.10 * Nu_kN * 1000 / fyd, 0.002 * Ac)
    As_max   = 0.04 * Ac
    As_final = max(As_comp, As_min)

    if As_final > As_max:
        msg = (f"As requis ({As_final:.0f} mm²) > As_max ({As_max:.0f} mm²). "
               "Augmenter la section du poteau.")
        log_alerte("POTEAU_SURFERAILLE", msg,
                   valeur_detectee=round(As_final), valeur_limite=round(As_max),
                   element=f"Poteau {b_mm}×{h_mm}mm {beton}")
        return {"erreur": msg, "As_requis_mm2": round(As_final),
                "As_max_mm2": round(As_max)}

    choix     = _choisir_barres_poteau(As_final)
    As_fourni = choix["As_fourni_mm2"]
    cadres    = _cadres_transversaux(choix["diametre_mm"], b_mm)

    # — ELS Contraintes —
    Ns_kN    = Gs + Qs if (Gs + Qs) > 0 else Nu_kN / 1.35
    n_coef   = Es / Ecm
    Ac_hom   = Ac + (n_coef - 1) * As_fourni
    sigma_c  = (Ns_kN * 1000) / Ac_hom
    sigma_s  = n_coef * sigma_c

    sigma_c_max = 0.6 * fck
    sigma_s_max = 0.8 * fyd

    # — Vérifications —
    Nrd_total_kN = (Ac * fcd + As_fourni * fyd) / 1000
    verifs = {
        "ELU_compression": {
            "Nu_kN":          round(Nu_kN, 2),
            "Nrd_total_kN":   round(Nrd_total_kN, 2),
            "Nrd_beton_kN":   round(Nrd_beton_kN, 2),
            "beton_seul":     Nu_kN <= Nrd_beton_kN,
            "statut":         _statut(Nu_kN, Nrd_total_kN),
        },
        "ELU_flambement": {
            "lambda":          round(lambda_, 1),
            "lambda_lim":      round(lambda_lim, 1),
            "poteau_elance":   poteau_elance,
            "Med_2ordre_kNm":  round(Med_2ordre_kNm, 3),
            "Med_total_kNm":   round(Med_total_kNm, 3),
            "statut":          "ORANGE" if poteau_elance else "VERT",
        },
        "ELU_excentricite": {
            "e_min_mm":    round(e_min, 1),
            "Med_min_kNm": round(Med_min_kNm, 3),
            "statut":      "VERT",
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
    }

    tous    = [v["statut"] for v in verifs.values()]
    if "ROUGE" in tous:
        verdict = "NON CONFORME"
    elif "ORANGE" in tous:
        verdict = ("CONFORME — FLAMBEMENT À SURVEILLER"
                   if poteau_elance else "CONFORME — PROCHE DES LIMITES")
    else:
        verdict = "CONFORME"

    if verdict == "NON CONFORME":
        log_alerte("POTEAU_NON_CONFORME",
                   "Vérification EC2 poteau échouée.",
                   element=f"Poteau {b_mm}×{h_mm}mm Nu={Nu_kN}kN {beton}/{acier}",
                   action_recommandee="Revoir section ou classe de béton.")

    resultat = {
        "version": VERSION,
        "geometrie": {
            "b_mm": b_mm, "h_mm": h_mm, "Ac_mm2": Ac, "l0_mm": l0_mm,
        },
        "materiaux": {
            "beton": beton, "acier": acier,
            "fck": fck, "fcd": fcd, "fyd": fyd, "Ecm": Ecm,
        },
        "armatures_longitudinales": {
            "As_requis_mm2": round(As_final),
            "As_min_mm2":    round(As_min),
            "As_max_mm2":    round(As_max),
            "choix":         choix,
            "As_mm2":        As_fourni,
        },
        "armatures_transversales": cadres,
        "verifications": verifs,
        "verdict":       verdict,
        # Alias rétrocompatibilité
        "b":            b_mm, "h": h_mm,
        "Nu_kN":        round(Nu_kN, 2),
        "beton":        beton, "fcd": fcd, "fyd": fyd,
        "Nrd_beton_kN": round(Nrd_beton_kN, 2),
        "As_mm2":       As_fourni,
        "choix_barres": choix["notation"],
    }

    log(
        module="calcul_poteau",
        user_input=(f"Nu={Nu}{Nu_unite} b={b}{b_unite} h={h}{h_unite} "
                    f"l0={l0}{l0_unite} {beton}/{acier}"),
        output=f"{verdict} — As={As_final:.0f}mm² — λ={lambda_:.1f}",
    )

    return resultat


# ---------------------------------------------------------------------------
# Tests rapides
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    cas = [
        {"Nu": 500,  "b": 300, "h": 300, "beton": "C25/30",
         "b_unite": "mm", "h_unite": "mm", "l0": 3.0, "l0_unite": "m"},
        {"Nu": 1200, "b": 350, "h": 350, "beton": "C30/37",
         "b_unite": "mm", "h_unite": "mm", "l0": 4.5, "l0_unite": "m"},
        {"Nu": 2000, "b": 400, "h": 400, "beton": "C35/45",
         "b_unite": "mm", "h_unite": "mm", "l0": 6.0, "l0_unite": "m"},
    ]
    print(f"\n=== Tests poteau EC2 ({VERSION}) ===\n")
    for i, c in enumerate(cas, 1):
        r = calculer_poteau(**c)
        if "erreur" in r:
            print(f"  Cas {i} : ERREUR — {r['erreur']}")
        else:
            v = r["verifications"]
            print(f"  Cas {i} : {r['verdict']}")
            print(f"    As = {r['armatures_longitudinales']['choix']['notation']}"
                  f"  ({r['armatures_longitudinales']['As_requis_mm2']} mm² requis)")
            print(f"    λ  = {v['ELU_flambement']['lambda']}"
                  f"  (lim {v['ELU_flambement']['lambda_lim']:.1f})"
                  f"  [{v['ELU_flambement']['statut']}]")
            print(f"    Cadres : {r['armatures_transversales']['notation']}")
            print()