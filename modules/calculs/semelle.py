"""
modules/calcul/semelle.py — Projet Compagnon
Dimensionnement et vérification de semelles isolées en béton armé.
Conforme EN 1992-1-1 (Eurocode 2).

Enrichissements v2 :
  - Ferraillage complet : moment de flexion de la semelle → As
  - Poinçonnement EC2 §6.4 : périmètre de contrôle u1, vérification vEd vs vRd,c
  - Débord d'about : vérification du porte-à-faux
  - Armatures min/max EC2 §9.8.2
  - ELS : contrainte de contact sol (charge de service)
  - Charge ELS correctement estimée (Nu/1.35 si non fournie)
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

VERSION = "EC2-SEMELLE-ELU-ELS-v2.0"

# ---------------------------------------------------------------------------
# Catalogue barres (même que poutre/poteau)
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

def _choisir_barres_semelle(As_requis_m: float, L_semelle_mm: float) -> dict:
    """
    Sélectionne n barres sur la largeur de la semelle pour couvrir As_requis_m (mm²/m).
    L_semelle_mm : largeur de la semelle (mm).
    """
    L_m = L_semelle_mm / 1000
    As_total = As_requis_m * L_m   # mm² total sur la largeur

    candidats = []
    for diam, as_1 in BARRES_DISPO.items():
        n = math.ceil(As_total / as_1)
        if 3 <= n <= 20:
            espacement = round((L_semelle_mm - 2 * 75) / (n - 1)) if n > 1 else L_semelle_mm
            espacement = max(espacement, 100)   # min 100mm EC2 §8.2
            candidats.append((n, diam, round(n * as_1, 1), espacement))

    if not candidats:
        diam, as_1 = 16, 201.1
        n = math.ceil(As_total / as_1)
        return {"n": n, "diametre_mm": diam,
                "As_fourni_mm2": round(n * as_1, 1),
                "As_fourni_mm2_m": round(n * as_1 / L_m, 1),
                "espacement_mm": 150,
                "notation": f"{n}HA{diam} e≈150mm"}

    candidats.sort(key=lambda x: x[2])
    n, diam, as_f, esp = candidats[0]
    return {
        "n":                n,
        "diametre_mm":      diam,
        "As_fourni_mm2":    as_f,
        "As_fourni_mm2_m":  round(as_f / L_m, 1),
        "espacement_mm":    esp,
        "notation":         f"{n}HA{diam} e≈{esp}mm",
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
def calculer_semelle(
    Nu: float,
    q_sol: float,
    a: float = 300.0,
    b_poteau: float | None = None,
    beton: str = "C25/30",
    acier: str = "B500B",
    Nu_unite: str = "kN",
    a_unite: str = "mm",
    q_sol_unite: str = "kPa",
    Ns: float | None = None,    # charge de service ELS (kN) — estimée si None
    enrobage_mm: float = 50.0,  # enrobage semelle (béton de propreté → 50mm)
) -> dict:
    """
    Dimensionne et vérifie une semelle isolée carrée en BA selon EC2.

    Args:
        Nu       : Effort normal ELU (kN).
        q_sol    : Contrainte admissible du sol (kPa = kN/m²).
        a        : Côté du poteau dans le sens x (mm).
        b_poteau : Côté du poteau dans le sens y (mm) — carré si None.
        beton    : Classe de béton.
        acier    : Nuance acier BA.
        Ns       : Charge de service ELS (kN) — si None, estimée à Nu/1.35.
        enrobage_mm : Enrobage (50mm recommandé pour fondation).
    """

    # — Normalisation —
    Nu_kN   = normaliser_charge(Nu, Nu_unite)
    a_mm    = normaliser_longueur(a, a_unite)
    b_mm_p  = a_mm if b_poteau is None else normaliser_longueur(b_poteau, a_unite)
    Ns_kN   = Ns if Ns is not None else Nu_kN / 1.35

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
    fyd  = acier_data["fyd"]

    # — Géométrie semelle —
    S_nec_m2  = Nu_kN / q_sol              # m² surface nécessaire ELU
    cote_m    = math.sqrt(S_nec_m2)        # côté semelle carré (m)
    cote_mm   = math.ceil(cote_m * 1000 / 50) * 50   # arrondi sup à 50mm

    # Hauteur : porte-à-faux / 2 (règle pratique) + vérification poinçonnement
    debord_mm = (cote_mm - a_mm) / 2       # porte-à-faux de chaque côté
    h_mm      = max(300.0, debord_mm / 2)  # h ≥ debord/2 et ≥ 300mm
    h_mm      = math.ceil(h_mm / 50) * 50  # arrondi sup à 50mm
    d_mm      = h_mm - enrobage_mm

    # — ELU : Contrainte de contact sol —
    S_fournie_m2 = (cote_mm / 1000) ** 2
    sigma_sol_elu = Nu_kN / S_fournie_m2   # kPa

    # — ELU : Flexion du porte-à-faux —
    # Moment à l'encastrement (face du poteau) par mètre de largeur
    sigma_sol_kNm2 = sigma_sol_elu          # kN/m²
    bras_m         = debord_mm / 1000       # m
    Mx_kNm_m       = sigma_sol_kNm2 * bras_m**2 / 2  # kN·m/m

    As_req_mm2_m = Mx_kNm_m * 1_000_000 / (0.9 * d_mm * fyd)

    # Armatures min EC2 §9.8.2
    As_min_mm2_m = max(0.26 * fctm / fyd * 1000 * d_mm,
                       0.0013 * 1000 * d_mm)
    As_max_mm2_m = 0.04 * 1000 * h_mm

    As_final_mm2_m = max(As_req_mm2_m, As_min_mm2_m)

    if As_final_mm2_m > As_max_mm2_m:
        msg = (f"As requis ({As_final_mm2_m:.0f} mm²/m) > As_max. "
               "Augmenter la hauteur de la semelle.")
        log_alerte("SEMELLE_SURFERAILLEE", msg,
                   valeur_detectee=round(As_final_mm2_m),
                   valeur_limite=round(As_max_mm2_m),
                   element=f"Semelle {cote_mm}mm {beton}")
        return {"erreur": msg}

    choix_x = _choisir_barres_semelle(As_final_mm2_m, cote_mm)
    choix_y = choix_x   # semelle carrée → même ferraillage dans les deux sens

    # — ELU : Poinçonnement EC2 §6.4 —
    # Périmètre de contrôle u1 à 2d du nu du poteau
    u1_mm   = 2 * (a_mm + b_mm_p) + 2 * math.pi * 2 * d_mm
    # Effort de poinçonnement
    beta    = 1.15    # excentricité forfaitaire (cas courant EC2 §6.4.3(6))
    vEd_kN_m = beta * Nu_kN / (u1_mm / 1000)   # kN/m

    # Résistance béton au poinçonnement
    rho_l   = min(As_final_mm2_m / (1000 * d_mm), 0.02)
    k_p     = min(1 + math.sqrt(200 / d_mm), 2.0)
    vRdc_MPa = (0.18 / 1.5) * k_p * (100 * rho_l * fck) ** (1/3)
    vRdc_kN_m = vRdc_MPa * d_mm     # kN/m (sur 1mm de périmètre × d)

    # — ELS : Contrainte de contact sol —
    sigma_sol_els = Ns_kN / S_fournie_m2   # kPa

    # — Assemblage vérifications —
    verifs = {
        "ELU_sol": {
            "sigma_sol_kPa":   round(sigma_sol_elu, 1),
            "q_sol_adm_kPa":   q_sol,
            "statut":          _statut(sigma_sol_elu, q_sol),
        },
        "ELU_flexion": {
            "debord_mm":         round(debord_mm, 0),
            "Mx_kNm_m":          round(Mx_kNm_m, 3),
            "As_req_mm2_m":      round(As_req_mm2_m),
            "As_min_mm2_m":      round(As_min_mm2_m),
            "As_fourni_mm2_m":   choix_x["As_fourni_mm2_m"],
            "statut":            _statut(As_req_mm2_m, choix_x["As_fourni_mm2_m"]),
        },
        "ELU_poinconnement": {
            "u1_mm":       round(u1_mm, 0),
            "vEd_kN_m":    round(vEd_kN_m, 2),
            "vRdc_kN_m":   round(vRdc_kN_m, 2),
            "statut":      _statut(vEd_kN_m, vRdc_kN_m),
        },
        "ELS_sol": {
            "sigma_sol_els_kPa": round(sigma_sol_els, 1),
            "q_sol_adm_kPa":     q_sol,
            "statut":            _statut(sigma_sol_els, q_sol),
        },
    }

    tous = [v["statut"] for v in verifs.values()]
    if "ROUGE" in tous:
        verdict = "NON CONFORME"
    elif "ORANGE" in tous:
        verdict = "CONFORME — PROCHE DES LIMITES"
    else:
        verdict = "CONFORME"

    if verdict == "NON CONFORME":
        log_alerte("SEMELLE_NON_CONFORME",
                   "Vérification EC2 semelle échouée.",
                   element=f"Semelle {cote_mm}mm Nu={Nu_kN}kN q_sol={q_sol}kPa",
                   action_recommandee="Revoir cote, hauteur ou contrainte sol admissible.")

    resultat = {
        "version":  VERSION,
        "geometrie": {
            "cote_semelle_mm":  cote_mm,
            "hauteur_mm":       h_mm,
            "d_mm":             round(d_mm),
            "debord_mm":        round(debord_mm),
            "S_fournie_m2":     round(S_fournie_m2, 3),
        },
        "materiaux": {
            "beton": beton, "acier": acier,
            "fck": fck, "fcd": fcd, "fyd": fyd,
        },
        "charges": {
            "Nu_kN":  round(Nu_kN, 2),
            "Ns_kN":  round(Ns_kN, 2),
            "q_sol_kPa": q_sol,
        },
        "armatures": {
            "sens_x": choix_x,
            "sens_y": choix_y,
            "As_requis_mm2_m": round(As_final_mm2_m),
        },
        "verifications": verifs,
        "verdict":       verdict,
        # Alias rétrocompatibilité
        "Nu_kN":           round(Nu_kN, 2),
        "q_sol_kPa":       q_sol,
        "a_poteau_mm":     a_mm,
        "b_poteau_mm":     b_mm_p,
        "S_necessaire_m2": round(S_nec_m2, 3),
        "cote_semelle_mm": cote_mm,
        "hauteur_mm":      h_mm,
        "beton":           beton,
    }

    log(
        module="calcul_semelle",
        user_input=(f"Nu={Nu}{Nu_unite} q_sol={q_sol}{q_sol_unite} "
                    f"a={a}{a_unite} {beton}/{acier}"),
        output=(f"{verdict} — cote={cote_mm}mm h={h_mm}mm "
                f"As={As_final_mm2_m:.0f}mm²/m"),
    )

    return resultat


# ---------------------------------------------------------------------------
# Tests rapides
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    cas = [
        {"Nu": 800,  "q_sol": 150, "a": 300, "beton": "C25/30"},
        {"Nu": 1500, "q_sol": 200, "a": 350, "beton": "C30/37",
         "a_unite": "mm", "Nu_unite": "kN"},
        {"Nu": 500,  "q_sol": 100, "a": 250, "beton": "C25/30"},
    ]
    print(f"\n=== Tests semelle EC2 ({VERSION}) ===\n")
    for i, c in enumerate(cas, 1):
        r = calculer_semelle(**c)
        if "erreur" in r:
            print(f"  Cas {i} : ERREUR — {r['erreur']}")
        else:
            v = r["verifications"]
            print(f"  Cas {i} : {r['verdict']}")
            print(f"    Cote={r['cote_semelle_mm']}mm  h={r['hauteur_mm']}mm")
            print(f"    As   = {r['armatures']['sens_x']['notation']}")
            print(f"    σsol = {v['ELU_sol']['sigma_sol_kPa']}kPa"
                  f" / {v['ELU_sol']['q_sol_adm_kPa']}kPa"
                  f" [{v['ELU_sol']['statut']}]")
            print(f"    Poinç: vEd={v['ELU_poinconnement']['vEd_kN_m']}kN/m"
                  f" / vRdc={v['ELU_poinconnement']['vRdc_kN_m']}kN/m"
                  f" [{v['ELU_poinconnement']['statut']}]")
            print()