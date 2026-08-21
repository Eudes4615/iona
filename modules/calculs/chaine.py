"""
modules/calcul/chaine.py — Projet Compagnon
Descente de charges automatique et chaînage structurel complet.
Du toit jusqu'aux fondations.

Enrichissements v2 :
  - Validation du dictionnaire projet avant tout calcul
  - Séparation G (permanent) et Q (exploitation) dans toute la chaîne
  - Coefficients ELU (1.35G + 1.5Q) appliqués au bon niveau
  - Poids propre des poutres et poteaux intégré dans la descente
  - Trame configurable : nb_poutres_par_dalle, nb_poteaux, nb_travees
  - Rapport de synthèse structuré avec verdicts par élément
  - Alertes si un élément est NON CONFORME
  - Cohérence totale avec poutre/dalle/poteau/semelle v2
  - Cohérence avec logger.py et normalisation.py
"""

from __future__ import annotations
import sys
import os
import math
from dataclasses import dataclass, field

# Résolution du chemin racine (robuste quel que soit le cwd)
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)
)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from modules.calculs.poutre  import calculer_poutre
from modules.calculs.poteau  import calculer_poteau
from modules.calculs.semelle import calculer_semelle
from modules.calculs.dalle   import calculer_dalle
from utils.logger import log, log_alerte

# ---------------------------------------------------------------------------
# Constantes physiques
# ---------------------------------------------------------------------------
GAMMA_BETON_KN_M3 = 25.0   # kN/m³ — béton armé
GAMMA_G           = 1.35   # coefficient ELU charges permanentes
GAMMA_Q           = 1.50   # coefficient ELU charges variables


# ---------------------------------------------------------------------------
# Validation du dictionnaire projet
# ---------------------------------------------------------------------------
CHAMPS_REQUIS = [
    "nom", "beton",
    "epaisseur_dalle", "portee_dalle", "largeur_dalle",
    "charge_permanente", "charge_exploitation",
    "portee_poutre_max", "section_poutre_b",
    "section_poteau_b", "section_poteau_h",
    "contrainte_sol",
]

CHAMPS_STRICTEMENT_POSITIFS = {
    "epaisseur_dalle", "portee_dalle", "largeur_dalle",
    "portee_poutre_max", "section_poutre_b",
    "section_poteau_b", "section_poteau_h", "contrainte_sol",
}

def _valider_projet(projet: dict) -> list[str]:
    """Retourne la liste des champs manquants ou invalides."""
    erreurs = []
    for champ in CHAMPS_REQUIS:
        if champ not in projet:
            erreurs.append(f"Champ manquant : '{champ}'")
        elif champ not in {"nom", "beton"}:
            try:
                v = float(projet[champ])
                if champ in CHAMPS_STRICTEMENT_POSITIFS and v <= 0:
                    erreurs.append(f"'{champ}' doit être strictement positif (reçu : {v})")
                elif v < 0:
                    erreurs.append(f"'{champ}' doit être positif (reçu : {v})")
            except (TypeError, ValueError):
                erreurs.append(f"'{champ}' doit être numérique (reçu : {projet[champ]!r})")

    for champ in ("etages", "nb_poutres"):
        if champ in projet:
            valeur = projet[champ]
            if isinstance(valeur, bool) or not isinstance(valeur, int) or valeur < 1:
                erreurs.append(f"'{champ}' doit être un entier supérieur ou égal à 1 (reçu : {valeur!r})")
    return erreurs


# ---------------------------------------------------------------------------
# Extraction du nombre d'étages depuis le nom du projet
# ---------------------------------------------------------------------------
def _extraire_etages(nom: str) -> int:
    """
    Extrait le nombre d'étages depuis le nom du projet.
    Ex : "R+2"→3, "R+0"→1, "Maison R+1"→2, "Inconnu"→2 (défaut).
    """
    import re
    m = re.search(r"R\+(\d+)", nom, re.IGNORECASE)
    if m:
        return int(m.group(1)) + 1
    m = re.search(r"R(\d+)", nom, re.IGNORECASE)
    if m:
        return int(m.group(1)) + 1
    return 2   # défaut prudent


# ---------------------------------------------------------------------------
# Calcul des charges de la dalle
# ---------------------------------------------------------------------------
def charge_dalle(
    epaisseur_mm: float,
    portee_mm: float,
    largeur_mm: float,
    charge_perm_kN_m2: float,
    charge_expl_kN_m2: float,
) -> dict:
    """
    Charge totale d'une dalle (kN) avec séparation G / Q.

    Returns:
        dict avec poids propre, G, Q, totaux ELS et ELU.
    """
    surface_m2    = (portee_mm / 1000) * (largeur_mm / 1000)
    ep_m          = epaisseur_mm / 1000
    pp_kNm2       = GAMMA_BETON_KN_M3 * ep_m          # kN/m² poids propre
    G_kNm2        = charge_perm_kN_m2 + pp_kNm2       # charges permanentes
    Q_kNm2        = charge_expl_kN_m2

    G_kN          = G_kNm2 * surface_m2
    Q_kN          = Q_kNm2 * surface_m2
    total_els_kN  = G_kN + Q_kN
    total_elu_kN  = GAMMA_G * G_kN + GAMMA_Q * Q_kN

    return {
        "surface_m2":           round(surface_m2, 3),
        "pp_kN_m2":             round(pp_kNm2, 3),
        "G_kN_m2":              round(G_kNm2, 3),
        "Q_kN_m2":              round(Q_kNm2, 3),
        "G_total_kN":           round(G_kN, 2),
        "Q_total_kN":           round(Q_kN, 2),
        "total_els_kN":         round(total_els_kN, 2),
        "total_elu_kN":         round(total_elu_kN, 2),
        # Alias rétrocompatibilité
        "poids_propre_kN":      round(pp_kNm2 * surface_m2, 2),
        "charge_permanente_kN": round(G_kN, 2),
        "charge_exploitation_kN": round(Q_kN, 2),
        "total_kN":             round(total_els_kN, 2),
    }


# ---------------------------------------------------------------------------
# Poids propre poutre
# ---------------------------------------------------------------------------
def poids_propre_poutre_kNm(b_mm: float, h_mm: float) -> float:
    """Poids propre linéique d'une poutre (kN/m)."""
    return round(GAMMA_BETON_KN_M3 * (b_mm / 1000) * (h_mm / 1000), 3)


# ---------------------------------------------------------------------------
# Charge linéique sur poutre
# ---------------------------------------------------------------------------
def charge_sur_poutre(
    G_dalle_kN: float,
    Q_dalle_kN: float,
    portee_poutre_mm: float,
    b_poutre_mm: float,
    h_poutre_mm: float,
    nb_poutres: int = 2,
) -> dict:
    """
    Charge linéique (kN/m) sur une poutre avec séparation G / Q.
    Inclut le poids propre de la poutre.
    """
    nb_poutres = max(nb_poutres, 1)
    L_m        = portee_poutre_mm / 1000

    G_par_poutre_kN = G_dalle_kN / nb_poutres
    Q_par_poutre_kN = Q_dalle_kN / nb_poutres

    pp_poutre_kNm   = poids_propre_poutre_kNm(b_poutre_mm, h_poutre_mm)

    g_kNm = G_par_poutre_kN / L_m + pp_poutre_kNm   # kN/m permanents
    q_kNm = Q_par_poutre_kN / L_m                    # kN/m variables

    charge_lin_els = g_kNm + q_kNm
    charge_lin_elu = GAMMA_G * g_kNm + GAMMA_Q * q_kNm

    return {
        "g_kN_m":               round(g_kNm, 3),
        "q_kN_m":               round(q_kNm, 3),
        "pp_poutre_kN_m":       round(pp_poutre_kNm, 3),
        "charge_lineique_els":  round(charge_lin_els, 3),
        "charge_lineique_elu":  round(charge_lin_elu, 3),
        # Alias rétrocompatibilité
        "charge_lineique_kN_m": round(charge_lin_els, 3),
        "charge_par_poutre_kN": round((G_par_poutre_kN + Q_par_poutre_kN), 2),
    }


# ---------------------------------------------------------------------------
# Réaction d'appui d'une poutre
# ---------------------------------------------------------------------------
def reaction_poutre(
    g_kNm: float,
    q_kNm: float,
    portee_mm: float,
) -> dict:
    """Réactions d'appui ELS et ELU d'une poutre bi-appuyée."""
    L_m   = portee_mm / 1000
    R_els = (g_kNm + q_kNm) * L_m / 2
    R_elu = (GAMMA_G * g_kNm + GAMMA_Q * q_kNm) * L_m / 2
    return {
        "R_els_kN": round(R_els, 2),
        "R_elu_kN": round(R_elu, 2),
    }


# ---------------------------------------------------------------------------
# Cumul de charge sur poteau (descente multi-étages)
# ---------------------------------------------------------------------------
def cumul_charge_poteau(
    reactions_par_etage: list[dict],
    nb_etages: int,
    b_poteau_mm: float,
    h_poteau_mm: float,
    hauteur_etage_m: float = 3.0,
) -> dict:
    """
    Cumul des charges sur un poteau sur plusieurs étages.
    Inclut le poids propre du poteau à chaque niveau.
    """
    pp_poteau_kN_etage = (GAMMA_BETON_KN_M3
                          * (b_poteau_mm / 1000)
                          * (h_poteau_mm / 1000)
                          * hauteur_etage_m)

    G_etage = sum(r["R_els_kN"] for r in reactions_par_etage)
    Q_etage = 0.0   # les réactions contiennent déjà G+Q; on les traite en ELU

    # Charge ELU totale : réactions ELU cumulées + poids propres poteaux
    R_elu_etage  = sum(r["R_elu_kN"] for r in reactions_par_etage)
    Nu_total_kN  = R_elu_etage * nb_etages + pp_poteau_kN_etage * nb_etages * GAMMA_G
    Ns_total_kN  = G_etage * nb_etages + pp_poteau_kN_etage * nb_etages

    return {
        "charge_els_par_etage_kN":  round(G_etage, 2),
        "R_elu_par_etage_kN":       round(R_elu_etage, 2),
        "pp_poteau_kN_etage":       round(pp_poteau_kN_etage, 2),
        "nb_etages":                nb_etages,
        "Nu_total_kN":              round(Nu_total_kN, 2),
        "Ns_total_kN":              round(Ns_total_kN, 2),
        # Alias rétrocompatibilité
        "charge_par_etage_kN":      round(G_etage, 2),
        "charge_totale_poteau_kN":  round(Nu_total_kN, 2),
    }


# ---------------------------------------------------------------------------
# Descente de charges (sans calcul EC2)
# ---------------------------------------------------------------------------
def chainer_projet(projet: dict) -> dict:
    """
    Descente de charges : dalle → poutre → poteau → semelle.
    Retourne les charges à chaque niveau sans lancer les vérifications EC2.
    """
    erreurs = _valider_projet(projet)
    if erreurs:
        return {"erreur": "Projet invalide", "details": erreurs}

    etages = projet.get("etages") or _extraire_etages(projet["nom"])

    # — Dalle —
    d = charge_dalle(
        projet["epaisseur_dalle"],
        projet["portee_dalle"],
        projet["largeur_dalle"],
        projet["charge_permanente"],
        projet["charge_exploitation"],
    )

    # — Poutre (hauteur estimée L/10) —
    h_poutre_est = projet["portee_poutre_max"] / 10
    p = charge_sur_poutre(
        G_dalle_kN=d["G_total_kN"],
        Q_dalle_kN=d["Q_total_kN"],
        portee_poutre_mm=projet["portee_poutre_max"],
        b_poutre_mm=projet["section_poutre_b"],
        h_poutre_mm=h_poutre_est,
        nb_poutres=projet.get("nb_poutres", 2),
    )

    # — Réaction —
    R = reaction_poutre(p["g_kN_m"], p["q_kN_m"], projet["portee_poutre_max"])

    # — Poteau (2 poutres convergent sur le poteau central) —
    col = cumul_charge_poteau(
        reactions_par_etage=[R, R],
        nb_etages=etages,
        b_poteau_mm=projet["section_poteau_b"],
        h_poteau_mm=projet["section_poteau_h"],
    )

    Nu  = col["Nu_total_kN"]
    S_m2 = Nu / projet["contrainte_sol"]

    return {
        "projet":            projet["nom"],
        "etages":            etages,
        "dalle":             d,
        "poutre":            p,
        "reaction_appui":    R,
        "poteau":            col,
        "semelle_avant_calcul": {
            "Nu_kN":              round(Nu, 2),
            "contrainte_sol_kPa": projet["contrainte_sol"],
            "surface_nec_m2":     round(S_m2, 3),
            "cote_nec_mm":        round(math.sqrt(S_m2) * 1000, 0),
        },
    }


# ---------------------------------------------------------------------------
# Chaînage complet + vérifications EC2
# ---------------------------------------------------------------------------
def chainer_et_calculer(projet: dict) -> dict:
    """
    Descente de charges + dimensionnement EC2 de chaque élément.

    Returns:
        Dict complet avec descente_charges + calculs + rapport_synthese.
    """
    erreurs = _valider_projet(projet)
    if erreurs:
        return {"erreur": "Projet invalide", "details": erreurs}

    # — Descente de charges —
    chaine = chainer_projet(projet)
    if "erreur" in chaine:
        return chaine

    etages = chaine["etages"]
    p      = chaine["poutre"]
    col    = chaine["poteau"]

    # — 1. Dalle —
    dalle = calculer_dalle(
        Lx=projet["portee_dalle"],
        Ly=projet["largeur_dalle"],
        q=projet["charge_exploitation"],
        g=projet["charge_permanente"],
        beton=projet["beton"],
        Lx_unite="mm", Ly_unite="mm",
        q_unite="kN/m²", g_unite="kN/m²",
    )

    # — 2. Poutre —
    poutre = calculer_poutre(

        L=projet["portee_poutre_max"],
        b=projet["section_poutre_b"],
        q=p["q_kN_m"],
        g=p["g_kN_m"],
        beton=projet["beton"],
        L_unite="mm", b_unite="mm",
        q_unite="kN/m", g_unite="kN/m",
    )

    # — 3. Poteau —
    poteau = calculer_poteau(
        Nu=col["Nu_total_kN"],
        b=projet["section_poteau_b"],
        h=projet["section_poteau_h"],
        beton=projet["beton"],
        Nu_unite="kN", b_unite="mm", h_unite="mm",
        l0=projet.get("hauteur_etage_mm", 3000),
        l0_unite="mm",
        Gs=col["Ns_total_kN"],
    )

    # — 4. Semelle —
    semelle = calculer_semelle(
        Nu=col["Nu_total_kN"],
        q_sol=projet["contrainte_sol"],
        a=projet["section_poteau_b"],
        beton=projet["beton"],
        Nu_unite="kN", a_unite="mm",
        Ns=col["Ns_total_kN"],
    )

    # — Rapport de synthèse —
    elements = {
        "dalle":   dalle,
        "poutre":  poutre,
        "poteau":  poteau,
        "semelle": semelle,
    }

    verdicts = {nom: e.get("verdict", "ERREUR") for nom, e in elements.items()}
    alertes  = [
        nom for nom, v in verdicts.items()
        if "NON CONFORME" in v or "ERREUR" in v
    ]

    if alertes:
        log_alerte(
            type_alerte="ELEMENTS_NON_CONFORMES",
            description=f"Éléments non conformes : {', '.join(alertes)}",
            element=projet["nom"],
            action_recommandee="Revoir les sections ou les charges des éléments signalés.",
        )

    verdict_global = (
        "NON CONFORME"            if any("NON CONFORME" in v for v in verdicts.values()) else
        "CONFORME — AVEC RÉSERVES" if any("PROCHE" in v for v in verdicts.values()) else
        "CONFORME"
    )

    log(
        module="chaine",
        user_input=projet["nom"],
        output=f"{verdict_global} — étages={etages} — alertes={alertes}",
        meta={"verdicts": verdicts},
    )

    return {
        "projet":           projet["nom"],
        "etages":           etages,
        "descente_charges": chaine,
        "calculs": {
            "dalle":   dalle,
            "poutre":  poutre,
            "poteau":  poteau,
            "semelle": semelle,
        },
        "rapport_synthese": {
            "verdict_global": verdict_global,
            "verdicts":       verdicts,
            "alertes":        alertes,
            "nb_elements":    len(elements),
            "nb_conformes":   sum(1 for v in verdicts.values() if "CONFORME" in v),
        },
    }


# ---------------------------------------------------------------------------
# Tests rapides
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    projet_test = {
        "nom":               "Maison R+2 Cotonou",
        "beton":             "C25/30",
        "epaisseur_dalle":   150,        # mm
        "portee_dalle":      4000,       # mm
        "largeur_dalle":     5000,       # mm
        "charge_permanente": 2.0,        # kN/m²
        "charge_exploitation":2.5,       # kN/m²
        "portee_poutre_max": 5000,       # mm
        "section_poutre_b":  250,        # mm
        "section_poteau_b":  300,        # mm
        "section_poteau_h":  300,        # mm
        "contrainte_sol":    150,        # kPa
        "nb_poutres":        2,
        "hauteur_etage_mm":  3000,
    }

    print("\n=== Test chaînage complet ===\n")
    r = chainer_et_calculer(projet_test)

    if "erreur" in r:
        print(f"ERREUR : {r['erreur']}")
        for d in r.get("details", []):
            print(f"  → {d}")
    else:
        print(f"Projet  : {r['projet']}")
        print(f"Étages  : {r['etages']}")
        print(f"Verdict : {r['rapport_synthese']['verdict_global']}")
        print()
        for elem, v in r["rapport_synthese"]["verdicts"].items():
            print(f"  {elem:<10} : {v}")
        if r["rapport_synthese"]["alertes"]:
            print(f"\n⚠️  Alertes : {r['rapport_synthese']['alertes']}")
        print()
        col = r["descente_charges"]["poteau"]
        print(f"  Nu poteau  : {col['Nu_total_kN']} kN")
        sem = r["calculs"]["semelle"]
        print(f"  Semelle    : {sem.get('cote_semelle_mm')} mm")
        print(f"  Ferraillage: {sem.get('armatures', {}).get('sens_x', {}).get('notation', 'N/A')}")