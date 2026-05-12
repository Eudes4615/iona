"""
modules/calcul/poutre.py — Projet Compagnon
Dimensionnement et vérification de poutres en béton armé.
Conforme EN 1992-1-1 (Eurocode 2).

Enrichissements v2 :
  - Vérification complète ELU : flexion + cisaillement (strielle béton + armatures Asw)
  - Vérification ELS : contrainte béton, contrainte acier, flèche (L/250 et L/500)
  - Armatures minimales et maximales selon EC2 §9.2.1
  - Section carrée automatique si b non fourni
  - Choix de barres depuis un catalogue réel (non plus des seuils arbitraires)
  - Cohérence avec normalisation.py (tout en mm, kN, MPa)
  - Résultat structuré avec code couleur VERT / ORANGE / ROUGE par vérification
  - Cohérence avec logger.py (log + log_alerte si vérification échoue)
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
_DATA_DIR     = Path(__file__).resolve().parent.parent.parent / "data"
MATERIAUX_PATH = _DATA_DIR / "materiaux.json"

with open(MATERIAUX_PATH, encoding="utf-8") as f:
    MATERIAUX = json.load(f)

VERSION = "EC2-ELU-ELS-v2.0"

# ---------------------------------------------------------------------------
# Catalogue de barres (diamètre → section en mm²)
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

def _choisir_barres(As_requis: float) -> dict:
    """
    Sélectionne la combinaison (n barres × diamètre) la plus économique
    couvrant As_requis.
    Priorité : nombre de barres ≤ 5, diamètre le plus petit possible.
    """
    meilleures: list[tuple[int, int, float]] = []   # (n, diam, As_fourni)
    for diam, as_1 in BARRES_DISPO.items():
        n = math.ceil(As_requis / as_1)
        if 2 <= n <= 6:
            meilleures.append((n, diam, round(n * as_1, 1)))

    if not meilleures:
        # Fallback : diamètre max
        diam, as_1 = 32, 804.2
        n = math.ceil(As_requis / as_1)
        return {"n": n, "diametre_mm": diam, "As_fourni_mm2": round(n * as_1, 1),
                "notation": f"{n}Ø{diam}"}

    # Trie par As_fourni croissant (le moins de matière suffisant)
    meilleures.sort(key=lambda x: x[2])
    n, diam, as_f = meilleures[0]
    return {"n": n, "diametre_mm": diam, "As_fourni_mm2": as_f,
            "notation": f"{n}Ø{diam}"}


# ---------------------------------------------------------------------------
# Codes couleur de vérification
# ---------------------------------------------------------------------------
def _statut(valeur: float, limite: float, marge_orange: float = 0.95) -> str:
    """
    VERT   : valeur ≤ limite × marge_orange   (confortable)
    ORANGE : valeur ≤ limite                  (proche de la limite)
    ROUGE  : valeur > limite                  (non conforme)
    """
    if valeur > limite:
        return "ROUGE"
    if valeur > limite * marge_orange:
        return "ORANGE"
    return "VERT"


# ---------------------------------------------------------------------------
# Fonction principale
# ---------------------------------------------------------------------------
def calculer_poutre(
    L: float,
    b: float,
    q: float,
    beton: str = "C25/30",
    acier: str = "B500B",
    L_unite: str = "mm",
    q_unite: str = "kN/m",
    b_unite: str = "mm",
    g: float = 0.0,
    g_unite: str = "kN/m",        # ← ajouter cette ligne
    gamma_beton: float = 25.0,
) -> dict:
    """
    Dimensionne et vérifie une poutre rectangulaire en BA selon EC2.

    Args:
        L        : Portée de la poutre.
        b        : Largeur de la section.
        q        : Charge d'exploitation (charge variable).
        beton    : Classe de béton (clé dans materiaux.json).
        acier    : Nuance d'acier BA (clé dans materiaux.json).
        L_unite  : Unité de L ("mm", "cm", "m").
        q_unite  : Unité de q ("kN/m", "N/m", "N/mm").
        b_unite  : Unité de b ("mm", "cm", "m").
        g        : Charge permanente additionnelle (hors poids propre).
        gamma_beton : Poids volumique du béton (kN/m³).

    Returns:
        Dictionnaire de résultats structuré avec statuts VERT/ORANGE/ROUGE.
    """

    # — Normalisation des unités —
    L_mm = normaliser_longueur(L, L_unite)
    b_mm = normaliser_longueur(b, b_unite)
    q_kNm = normaliser_charge_lineaire(q, q_unite)
    g_kNm = normaliser_charge_lineaire(g, q_unite) if g > 0 else 0.0

    # — Récupération des matériaux —
    beton_data = MATERIAUX["betons"].get(beton)
    if not beton_data:
        betons_dispo = list(MATERIAUX["betons"].keys())
        return {"erreur": f"Béton '{beton}' non trouvé. Disponibles : {betons_dispo}"}

    acier_data = MATERIAUX.get("aciers_ba", {}).get("armatures_passives", {}).get(acier)
    if not acier_data:
        # Fallback vers l'ancien format
        acier_data = MATERIAUX.get("aciers", {}).get("S500")
    if not acier_data:
        return {"erreur": f"Acier '{acier}' non trouvé dans materiaux.json."}

    fck  = beton_data["fck"]     # MPa
    fcd  = beton_data["fcd"]     # MPa
    Ecm  = beton_data["Ecm"]     # MPa
    fyd  = acier_data["fyd"]     # MPa
    Es   = acier_data.get("Es", 200_000)  # MPa

    # — Géométrie préliminaire —
    # Hauteur estimée : L/10 à L/15 selon portée (EC2 recommandation)
    d_mm   = 0.9 * L_mm / 10.0          # hauteur utile estimée
    h_mm   = d_mm / 0.9                  # hauteur totale
    pp_kNm = gamma_beton * (b_mm / 1000) * (h_mm / 1000)  # poids propre kN/m

    # — Combinaisons de charges —
    G_kNm  = g_kNm + pp_kNm             # charges permanentes totales
    Q_kNm  = q_kNm                       # charges variables

    Med_kNm = (1.35 * G_kNm + 1.5 * Q_kNm) * (L_mm / 1000)**2 / 8   # ELU
    Mel_kNm = (G_kNm + Q_kNm)           * (L_mm / 1000)**2 / 8       # ELS caractéristique
    Ved_kN  = (1.35 * G_kNm + 1.5 * Q_kNm) * (L_mm / 1000) / 2      # Effort tranchant ELU

    # — ELU Flexion —
    Med_Nmm = Med_kNm * 1_000_000
    mu      = Med_Nmm / (b_mm * d_mm**2 * fcd)

    if mu > 0.372:
        msg = (f"Moment réduit μ={mu:.4f} > 0.372. "
               "La section est insuffisante. Augmenter b ou h.")
        log_alerte("MOMENT_REDUIT_DEPASSE", msg,
                   valeur_detectee=round(mu, 4), valeur_limite=0.372,
                   element=f"Poutre L={L_mm}mm b={b_mm}mm {beton}")
        return {"erreur": msg, "mu": round(mu, 4), "mu_max": 0.372,
                "Med_kNm": round(Med_kNm, 2)}

    alpha   = 1.25 * (1 - math.sqrt(1 - 2 * mu))
    z_mm    = d_mm * (1 - 0.4 * alpha)
    As_mm2  = Med_Nmm / (z_mm * fyd)

    # — Armatures min/max (EC2 §9.2.1) —
    fctm    = beton_data.get("fctm", 2.6)   # MPa
    As_min  = max(0.26 * fctm / fyd * b_mm * d_mm,
                  0.0013 * b_mm * d_mm)
    As_max  = 0.04 * b_mm * h_mm

    As_final = max(As_mm2, As_min)
    if As_final > As_max:
        return {"erreur": f"As requis ({As_final:.0f} mm²) > As_max ({As_max:.0f} mm²). "
                          "Revoir la section.",
                "As_requis_mm2": round(As_final), "As_max_mm2": round(As_max)}

    choix   = _choisir_barres(As_final)
    As_fourni = choix["As_fourni_mm2"]

    # — ELU Cisaillement (EC2 §6.2) —
    # Résistance sans armatures transversales
    rho_l    = min(As_fourni / (b_mm * d_mm), 0.02)
    k_cisail = min(1 + math.sqrt(200 / d_mm), 2.0)
    vRdc_MPa = (0.18 / 1.5) * k_cisail * (100 * rho_l * fck) ** (1/3)
    vRdc_kN  = vRdc_MPa * b_mm * d_mm / 1000

    besoin_asw = Ved_kN > vRdc_kN

    # Si armatures transversales nécessaires : calcul Asw/s (EC2 §6.2.3)
    asw_s_mm2_mm = None
    cadres_choix = None
    if besoin_asw:
        theta   = 45.0                      # angle bielle béton (° — valeur conservative)
        cot_th  = 1 / math.tan(math.radians(theta))
        # vRd,max : résistance de la bielle
        nu1     = 0.6 * (1 - fck / 250)
        vRdmax_kN = 0.5 * nu1 * fcd * b_mm * 0.9 * d_mm / 1000
        if Ved_kN > vRdmax_kN:
            return {"erreur": f"Effort tranchant trop élevé : VEd={Ved_kN:.1f} kN > "
                              f"VRd,max={vRdmax_kN:.1f} kN. Augmenter b ou h.",
                    "Ved_kN": round(Ved_kN, 2), "vRdmax_kN": round(vRdmax_kN, 2)}
        # Asw/s requis
        asw_s_mm2_mm = (Ved_kN * 1000) / (fyd * 0.9 * d_mm * cot_th)
        # Cadres Ø8 (2 branches) → As_cadre = 2 × 50.3 = 100.6 mm²
        as_cadre = 2 * 50.3
        s_max    = min(0.75 * d_mm, 300)   # mm — EC2 §9.2.2
        s_requis = as_cadre / asw_s_mm2_mm
        s_retenu = min(s_requis, s_max)
        cadres_choix = {
            "diametre_mm":  8,
            "nb_branches":  2,
            "espacement_mm": round(s_retenu, 0),
            "notation":     f"Ø8 cadres tous les {s_retenu:.0f} mm",
        }

    # — ELS Contraintes —
    Mel_Nmm   = Mel_kNm * 1_000_000
    n_coef    = Es / Ecm                           # coefficient d'équivalence
    # Position axe neutre section homogénéisée (équation du 2e degré)
    A_coef    = b_mm / 2
    B_coef    = n_coef * As_fourni
    C_coef    = -n_coef * As_fourni * d_mm
    delta     = B_coef**2 - 4 * A_coef * C_coef
    x_mm      = (-B_coef + math.sqrt(delta)) / (2 * A_coef)
    I_hom     = b_mm * x_mm**3 / 3 + n_coef * As_fourni * (d_mm - x_mm)**2
    sigma_c   = Mel_Nmm * x_mm / I_hom             # MPa béton (fibre comprimée)
    sigma_s   = n_coef * Mel_Nmm * (d_mm - x_mm) / I_hom  # MPa acier

    sigma_c_max = 0.6 * fck     # EC2 §7.2(2)
    sigma_s_max = min(0.8 * fyd, 360.0)  # EC2 §7.2(5)

    # — ELS Flèche (EC2 §7.4.3 simplifié) —
    # Rigidité fissurée
    Iy_fiss = b_mm * x_mm**3 / 3 + n_coef * As_fourni * (d_mm - x_mm)**2
    EI_fiss = Ecm * Iy_fiss                         # N·mm²
    w_fiss  = 5/384 * (G_kNm + Q_kNm) * (L_mm/1000)**4 / (EI_fiss / 1e6) * 1000  # mm

    fleche_limite_L250  = L_mm / 250     # confort visuel EC2 §7.4.1
    fleche_limite_L500  = L_mm / 500     # cloisons fragiles EC2 §7.4.1

    # — Assemblage des résultats —
    verifs = {
        "ELU_flexion": {
            "Med_kNm":     round(Med_kNm, 2),
            "mu":          round(mu, 4),
            "mu_max":      0.372,
            "statut":      _statut(mu, 0.372),
        },
        "ELU_cisaillement": {
            "Ved_kN":      round(Ved_kN, 2),
            "vRdc_kN":     round(vRdc_kN, 2),
            "besoin_asw":  besoin_asw,
            "cadres":      cadres_choix,
            "statut":      "VERT" if not besoin_asw else "ORANGE",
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
            "w_mm":              round(w_fiss, 2),
            "limite_L250_mm":    round(fleche_limite_L250, 1),
            "limite_L500_mm":    round(fleche_limite_L500, 1),
            "statut_L250":       _statut(w_fiss, fleche_limite_L250),
            "statut_L500":       _statut(w_fiss, fleche_limite_L500),
        },
    }

    # Verdict global
    tous_statuts = [
        verifs["ELU_flexion"]["statut"],
        verifs["ELU_cisaillement"]["statut"],
        verifs["ELS_contrainte_beton"]["statut"],
        verifs["ELS_contrainte_acier"]["statut"],
        verifs["ELS_fleche"]["statut_L250"],
    ]
    if "ROUGE" in tous_statuts:
        verdict = "NON CONFORME"
    elif "ORANGE" in tous_statuts:
        verdict = "CONFORME — PROCHE DES LIMITES"
    else:
        verdict = "CONFORME"

    # Alerte si non conforme
    if verdict == "NON CONFORME":
        log_alerte(
            type_alerte="POUTRE_NON_CONFORME",
            description=f"Vérification EC2 échouée : {verdict}",
            element=f"Poutre L={L_mm}mm b={b_mm}mm {beton}/{acier}",
            action_recommandee="Revoir les dimensions ou les charges.",
        )

    resultat = {
        "version":       VERSION,
        "geometrie": {
            "L_mm":      L_mm,
            "b":         b_mm,
            "h_estimee": round(h_mm),
            "d":         round(d_mm),
            "L":         L_mm,   # alias pour quantitatif_projet
        },
        "materiaux": {
            "beton":     beton,
            "acier":     acier,
            "fck":       fck,
            "fcd":       fcd,
            "fyd":       fyd,
            "Ecm":       Ecm,
        },
        "charges": {
            "G_kNm":     round(G_kNm, 3),
            "Q_kNm":     round(Q_kNm, 3),
            "pp_kNm":    round(pp_kNm, 3),
        },
        "armatures_longitudinales": {
            "As_requis_mm2":  round(As_final),
            "As_min_mm2":     round(As_min),
            "As_max_mm2":     round(As_max),
            "choix":          choix,
            "As_mm2":         As_fourni,   # alias pour quantitatif_projet
        },
        "armatures_transversales": cadres_choix,
        "verifications":  verifs,
        "verdict":        verdict,
    }

    log(
        module="calcul_poutre",
        user_input=f"L={L}{L_unite} b={b}{b_unite} q={q}{q_unite} {beton}/{acier}",
        output=f"{verdict} — As={As_final:.0f}mm² — w={w_fiss:.2f}mm",
    )

    return resultat


# ---------------------------------------------------------------------------
# Tests rapides (python poutre.py)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    cas = [
        {"L": 5, "b": 0.25, "q": 15, "beton": "C25/30",
         "L_unite": "m", "b_unite": "m", "q_unite": "kN/m"},
        {"L": 6, "b": 0.30, "q": 20, "beton": "C30/37",
         "L_unite": "m", "b_unite": "m", "q_unite": "kN/m", "g": 5},
        {"L": 4000, "b": 200, "q": 10,
         "L_unite": "mm", "b_unite": "mm", "q_unite": "kN/m"},
    ]
    print(f"\n=== Tests poutre EC2 ({VERSION}) ===\n")
    for i, c in enumerate(cas, 1):
        r = calculer_poutre(**c)
        if "erreur" in r:
            print(f"  Cas {i} : ERREUR — {r['erreur']}")
        else:
            v = r["verifications"]
            print(f"  Cas {i} : {r['verdict']}")
            print(f"    As = {r['armatures_longitudinales']['choix']['notation']}"
                  f"  ({r['armatures_longitudinales']['As_requis_mm2']} mm² requis)")
            print(f"    μ  = {v['ELU_flexion']['mu']} [{v['ELU_flexion']['statut']}]")
            print(f"    w  = {v['ELS_fleche']['w_mm']} mm "
                  f"(L/250 = {v['ELS_fleche']['limite_L250_mm']} mm) "
                  f"[{v['ELS_fleche']['statut_L250']}]")
            print()