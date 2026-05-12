"""
modules/estimation.py — Projet Compagnon
Estimation financière des projets de génie civil.

Enrichissements v2 :
  - Validation des entrées (volumes négatifs, béton inconnu, etc.)
  - Calcul TVA configurable (18% Bénin par défaut)
  - Variantes de prix : économique / standard / premium
  - Ratio acier/béton (kg/m³) pour détection d'anomalies
  - Alerte si ratio hors plage normale (50–200 kg/m³)
  - Rapport structuré avec répartition en % par poste
  - Historique des estimations de la session
  - Cohérence avec logger.py (log_alerte) et normalisation.py
  - Prix locaux avec date de mise à jour pour traçabilité
"""

from __future__ import annotations
import json
import os
from datetime import datetime
from pathlib import Path
from dataclasses import dataclass, field, asdict

from utils.logger import log, log_alerte

# ---------------------------------------------------------------------------
# Chargement des prix locaux
# ---------------------------------------------------------------------------
_DATA_DIR  = Path(__file__).resolve().parent.parent / "data"
PRIX_PATH  = _DATA_DIR / "prix_locaux.json"

def _charger_prix() -> dict:
    try:
        with open(PRIX_PATH, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        # Prix de secours si le fichier est absent (démo / tests)
        return {
            "beton": {
                "C20/25": 80_000,
                "C25/30": 90_000,
                "C30/37": 105_000,
                "C35/45": 120_000,
            },
            "acier": {
                "HA":  1_200,
                "HA500B": 1_250,
                "TR":  900,
            },
            "coffrage": {"prix": 8_500},
            "main_oeuvre": {"gros_oeuvre": 0.35},
            "divers": {"transport": 0.08, "divers": 0.05},
            "tva": 0.18,
            "variantes": {
                "economique": 0.85,
                "standard":   1.00,
                "premium":    1.25,
            },
            "meta": {
                "devise":           "FCFA",
                "zone":             "Bénin",
                "date_maj":         "2026-01-01",
                "source":           "Prix de secours intégrés",
            }
        }

PRIX = _charger_prix()

# ---------------------------------------------------------------------------
# Plages normales pour alertes (ratios béton armé courant)
# ---------------------------------------------------------------------------
RATIO_ACIER_MIN_KG_M3 = 50    # en-dessous : sous-ferraillage probable
RATIO_ACIER_MAX_KG_M3 = 250   # au-dessus  : sur-ferraillage ou erreur de calcul

# ---------------------------------------------------------------------------
# Structure de résultat
# ---------------------------------------------------------------------------
@dataclass
class ResultatEstimation:
    quantitatif:  dict
    couts:        dict
    alertes:      list[str] = field(default_factory=list)
    meta:         dict      = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


# Historique de session (pour comparaison de variantes)
_historique_estimations: list[dict] = []


# ---------------------------------------------------------------------------
# Validation des entrées
# ---------------------------------------------------------------------------
def _valider_positif(valeur: float, nom: str) -> float:
    if valeur is None:
        raise ValueError(f"'{nom}' ne peut pas être None.")
    if valeur < 0:
        raise ValueError(f"'{nom}' doit être positif (reçu : {valeur}).")
    return float(valeur)

def _valider_beton(beton: str) -> str:
    if beton not in PRIX["beton"]:
        betons_dispos = list(PRIX["beton"].keys())
        raise ValueError(
            f"Béton '{beton}' inconnu. Disponibles : {betons_dispos}"
        )
    return beton

def _valider_acier(type_acier: str) -> str:
    if type_acier not in PRIX["acier"]:
        aciers_dispos = list(PRIX["acier"].keys())
        raise ValueError(
            f"Type d'acier '{type_acier}' inconnu. Disponibles : {aciers_dispos}"
        )
    return type_acier


# ---------------------------------------------------------------------------
# Fonctions d'estimation unitaires
# ---------------------------------------------------------------------------
def estimer_beton(
    volume_m3: float,
    beton: str = "C25/30",
    variante: str = "standard",
) -> dict:
    """
    Estime le coût du béton.

    Args:
        volume_m3 : Volume en m³.
        beton     : Classe de béton (doit exister dans prix_locaux.json).
        variante  : "economique" | "standard" | "premium".

    Returns:
        dict avec volume, prix unitaire, coût.
    """
    volume_m3 = _valider_positif(volume_m3, "volume_m3")
    beton     = _valider_beton(beton)

    prix_base = PRIX["beton"][beton]
    coeff     = PRIX.get("variantes", {}).get(variante, 1.0)
    prix_m3   = round(prix_base * coeff)
    cout      = round(volume_m3 * prix_m3)

    return {
        "volume_m3":      round(volume_m3, 3),
        "classe":         beton,
        "variante":       variante,
        "prix_unitaire":  prix_m3,
        "cout":           cout,
        "devise":         PRIX.get("meta", {}).get("devise", "FCFA"),
    }


def estimer_acier(
    masse_kg: float,
    type_acier: str = "HA",
    variante: str = "standard",
) -> dict:
    """
    Estime le coût de l'acier.

    Args:
        masse_kg   : Masse en kg.
        type_acier : "HA" | "HA500B" | "TR" (selon prix_locaux.json).
        variante   : "economique" | "standard" | "premium".
    """
    masse_kg   = _valider_positif(masse_kg, "masse_kg")
    type_acier = _valider_acier(type_acier)

    prix_base = PRIX["acier"][type_acier]
    coeff     = PRIX.get("variantes", {}).get(variante, 1.0)
    prix_kg   = round(prix_base * coeff)
    cout      = round(masse_kg * prix_kg)

    return {
        "masse_kg":      round(masse_kg, 1),
        "type":          type_acier,
        "variante":      variante,
        "prix_unitaire": prix_kg,
        "cout":          cout,
        "devise":        PRIX.get("meta", {}).get("devise", "FCFA"),
    }


def estimer_coffrage(
    surface_m2: float,
    variante: str = "standard",
) -> dict:
    """Estime le coût du coffrage."""
    surface_m2 = _valider_positif(surface_m2, "surface_m2")

    prix_base = PRIX["coffrage"]["prix"]
    coeff     = PRIX.get("variantes", {}).get(variante, 1.0)
    prix_m2   = round(prix_base * coeff)
    cout      = round(surface_m2 * prix_m2)

    return {
        "surface_m2":    round(surface_m2, 2),
        "variante":      variante,
        "prix_unitaire": prix_m2,
        "cout":          cout,
        "devise":        PRIX.get("meta", {}).get("devise", "FCFA"),
    }

def _normaliser_poutre(p: dict) -> dict:
    """Normalise le résultat poutre v1 ou v2 vers une structure à plat."""
    geo = p.get("geometrie", {})
    mat = p.get("materiaux", {})
    arm = p.get("armatures_longitudinales", {})
    return {
        "b":         p.get("b") or geo.get("b", 250),
        "h_estimee": p.get("h_estimee") or geo.get("h_estimee", 500),
        "L":         p.get("L") or geo.get("L_mm", 5000),
        "As_mm2":    p.get("As_mm2") or arm.get("As_mm2", 0),
        "beton":     p.get("beton") or mat.get("beton", "C25/30"),
    }

# ---------------------------------------------------------------------------
# Quantitatif à partir du résultat du module calcul
# ---------------------------------------------------------------------------
def quantitatif_projet(resultat: dict) -> dict:
    """
    Calcule les quantités (béton, acier, coffrage) à partir du résultat
    de chainer_et_calculer().

    Hypothèses intégrées :
      - 4 poutres par étage
      - 9 poteaux sur trame 3x3
      - Hauteur d'étage : 3.0 m
      - Densité acier : 7850 kg/m³ (→ facteur 0.00785 kg/mm²/m)
    """
    c = resultat["calculs"]
    c["poutre"] = _normaliser_poutre(c["poutre"])
    c      = resultat["calculs"]
    etages = int(resultat["etages"])

    if etages <= 0:
        raise ValueError(f"Le nombre d'étages doit être ≥ 1 (reçu : {etages}).")

    hauteur_etage  = 3.0          # m
    hauteur_totale = hauteur_etage * etages
    n_poteaux      = 9
    n_poutres      = 4

    # — Dalle —
    ep_dalle   = c["dalle"]["h_mm"] / 1000
    Lx         = c["dalle"]["Lx_mm"] / 1000
    Ly         = c["dalle"]["Ly_mm"] / 1000
    surf_dalle = Lx * Ly
    vol_dalle  = ep_dalle * surf_dalle * etages
    kg_dalle   = c["dalle"]["Asx_mm2_m"] * surf_dalle * etages * 0.00785

    # — Poutres —
    b_p        = (c["poutre"].get("b") or c["poutre"].get("geometrie", {}).get("b", 250)) / 1000
    h_p        = (c["poutre"].get("h_estimee") or c["poutre"].get("geometrie", {}).get("h_estimee", 500)) / 1000
    L_p        = (c["poutre"].get("L") or c["poutre"].get("geometrie", {}).get("L_mm", 5000)) / 1000
    vol_poutres = b_p * h_p * L_p * n_poutres * etages
    As_poutre   = (c["poutre"].get("As_mm2") or c["poutre"].get("armatures_longitudinales", {}).get("As_mm2", 0))
    kg_poutres  = As_poutre * L_p * n_poutres * etages * 0.00785

    # Coffrage poutres : 3 faces (soffit + 2 âmes)
    coff_poutres = (b_p + 2 * h_p) * L_p * n_poutres * etages

    # — Poteaux —
    b_col      = c["poteau"]["b"] / 1000
    h_col      = c["poteau"]["h"] / 1000
    vol_poteaux = b_col * h_col * hauteur_totale * n_poteaux
    kg_poteaux  = c["poteau"]["As_mm2"] * hauteur_totale * n_poteaux * 0.00785

    # Coffrage poteaux : 4 faces
    coff_poteaux = 4 * b_col * hauteur_totale * n_poteaux

    # — Semelles —
    cote_s     = c["semelle"]["cote_semelle_mm"] / 1000
    haut_s     = c["semelle"]["hauteur_mm"] / 1000
    vol_semelles = cote_s ** 2 * haut_s * n_poteaux

    # — Totaux —
    vol_total  = vol_dalle + vol_poutres + vol_poteaux + vol_semelles
    kg_total   = kg_dalle + kg_poutres + kg_poteaux
    coff_total = surf_dalle * etages + coff_poutres + coff_poteaux

    # — Ratio acier/béton —
    ratio_kg_m3 = round(kg_total / vol_total, 1) if vol_total > 0 else 0

    return {
        "beton": {
            "dalle_m3":   round(vol_dalle, 3),
            "poutre_m3":  round(vol_poutres, 3),
            "poteau_m3":  round(vol_poteaux, 3),
            "semelle_m3": round(vol_semelles, 3),
            "total_m3":   round(vol_total, 3),
        },
        "acier": {
            "dalle_kg":   round(kg_dalle, 1),
            "poutre_kg":  round(kg_poutres, 1),
            "poteau_kg":  round(kg_poteaux, 1),
            "total_kg":   round(kg_total, 1),
        },
        "coffrage": {
            "dalle_m2":   round(surf_dalle * etages, 2),
            "poutre_m2":  round(coff_poutres, 2),
            "poteau_m2":  round(coff_poteaux, 2),
            "total_m2":   round(coff_total, 2),
        },
        "ratios": {
            "acier_kg_m3_beton": ratio_kg_m3,
        },
        "hypotheses": {
            "n_poteaux":       n_poteaux,
            "n_poutres_etage": n_poutres,
            "hauteur_etage_m": hauteur_etage,
            "etages":          etages,
        },
    }


# ---------------------------------------------------------------------------
# Estimation complète avec alertes et rapport
# ---------------------------------------------------------------------------
def estimer_projet(
    resultat: dict,
    variante: str = "standard",
    avec_tva: bool = True,
) -> ResultatEstimation:
    """
    Estimation complète en FCFA avec alertes, TVA et rapport de répartition.

    Args:
        resultat  : Résultat de chainer_et_calculer().
        variante  : "economique" | "standard" | "premium".
        avec_tva  : Applique la TVA si True.

    Returns:
        ResultatEstimation (quantitatif + coûts + alertes + meta).
    """
    c = resultat["calculs"]
    c["poutre"] = _normaliser_poutre(c["poutre"])
    alertes: list[str] = []

    # — Quantitatif —
    q          = quantitatif_projet(resultat)
    beton_type = (resultat["calculs"]["poutre"].get("beton") or
              resultat["calculs"]["poutre"].get("materiaux", {}).get("beton", "C25/30"))

    # — Alerte ratio acier/béton —
    ratio = q["ratios"]["acier_kg_m3_beton"]
    if ratio < RATIO_ACIER_MIN_KG_M3:
        msg = (f"Ratio acier/béton faible : {ratio} kg/m³ "
               f"(min recommandé : {RATIO_ACIER_MIN_KG_M3} kg/m³). "
               "Vérifier le ferraillage.")
        alertes.append(msg)
        log_alerte(
            type_alerte="RATIO_ACIER_FAIBLE",
            description=msg,
            valeur_detectee=ratio,
            valeur_limite=RATIO_ACIER_MIN_KG_M3,
            element="Projet global",
            action_recommandee="Vérifier les sections d'armatures calculées.",
        )
    elif ratio > RATIO_ACIER_MAX_KG_M3:
        msg = (f"Ratio acier/béton élevé : {ratio} kg/m³ "
               f"(max recommandé : {RATIO_ACIER_MAX_KG_M3} kg/m³). "
               "Possible sur-ferraillage ou erreur de quantitatif.")
        alertes.append(msg)
        log_alerte(
            type_alerte="RATIO_ACIER_ELEVE",
            description=msg,
            valeur_detectee=ratio,
            valeur_limite=RATIO_ACIER_MAX_KG_M3,
            element="Projet global",
            action_recommandee="Vérifier les quantités d'acier calculées.",
        )

    # — Coûts matériaux —
    beton    = estimer_beton(q["beton"]["total_m3"],   beton_type, variante)
    acier    = estimer_acier(q["acier"]["total_kg"],   variante=variante)
    coffrage = estimer_coffrage(q["coffrage"]["total_m2"], variante)

    sous_total_mat = beton["cout"] + acier["cout"] + coffrage["cout"]

    # — Main d'œuvre, transport, divers —
    taux_mo       = PRIX["main_oeuvre"]["gros_oeuvre"]
    taux_transport = PRIX["divers"]["transport"]
    taux_divers   = PRIX["divers"]["divers"]

    main_oeuvre = round(sous_total_mat * taux_mo)
    transport   = round(sous_total_mat * taux_transport)
    divers      = round(sous_total_mat * taux_divers)

    total_ht    = sous_total_mat + main_oeuvre + transport + divers

    # — TVA —
    tva_montant = 0
    total_ttc   = total_ht
    if avec_tva:
        taux_tva    = PRIX.get("tva", 0.18)
        tva_montant = round(total_ht * taux_tva)
        total_ttc   = total_ht + tva_montant

    # — Répartition en % —
    def pct(val: float) -> float:
        return round(val / total_ttc * 100, 1) if total_ttc > 0 else 0.0

    couts = {
        "beton":               beton,
        "acier":               acier,
        "coffrage":            coffrage,
        "sous_total_materiaux":round(sous_total_mat),
        "main_oeuvre":         main_oeuvre,
        "transport":           transport,
        "divers":              divers,
        "total_ht":            total_ht,
        "tva":                 tva_montant,
        "total_ttc":           total_ttc,
        "devise":              PRIX.get("meta", {}).get("devise", "FCFA"),
        "repartition_pct": {
            "materiaux":   pct(sous_total_mat),
            "main_oeuvre": pct(main_oeuvre),
            "transport":   pct(transport),
            "divers":      pct(divers),
            "tva":         pct(tva_montant),
        },
    }

    meta = {
        "variante":      variante,
        "avec_tva":      avec_tva,
        "taux_tva":      PRIX.get("tva", 0.18),
        "timestamp":     datetime.now().isoformat(),
        "zone":          PRIX.get("meta", {}).get("zone", "Bénin"),
        "prix_date_maj": PRIX.get("meta", {}).get("date_maj", "inconnue"),
    }

    estimation = ResultatEstimation(
        quantitatif=q,
        couts=couts,
        alertes=alertes,
        meta=meta,
    )

    # Journal
    log(
        module="estimation",
        user_input=f"variante={variante}, étages={resultat.get('etages')}, béton={beton_type}",
        output=f"total_ttc={total_ttc:,.0f} FCFA",
        meta={"alertes": len(alertes)},
    )

    # Historique de session
    _historique_estimations.append({
        "timestamp": meta["timestamp"],
        "variante":  variante,
        "total_ttc": total_ttc,
        "alertes":   alertes,
    })

    return estimation


# ---------------------------------------------------------------------------
# Comparaison des trois variantes en un appel
# ---------------------------------------------------------------------------
def comparer_variantes(resultat: dict, avec_tva: bool = True) -> dict:
    """
    Calcule les estimations économique / standard / premium et les compare.

    Returns:
        dict avec les trois estimations et les écarts en % par rapport au standard.
    """
    comparaison = {}
    ref_ttc = None

    for variante in ("economique", "standard", "premium"):
        est = estimer_projet(resultat, variante=variante, avec_tva=avec_tva)
        ttc = est.couts["total_ttc"]
        comparaison[variante] = {
            "total_ttc": ttc,
            "devise":    est.couts["devise"],
        }
        if variante == "standard":
            ref_ttc = ttc

    # Écarts par rapport au standard
    if ref_ttc and ref_ttc > 0:
        for v, data in comparaison.items():
            data["ecart_vs_standard_pct"] = round(
                (data["total_ttc"] - ref_ttc) / ref_ttc * 100, 1
            )

    return comparaison


# ---------------------------------------------------------------------------
# Historique de session
# ---------------------------------------------------------------------------
def get_historique() -> list[dict]:
    """Retourne les estimations calculées depuis le démarrage."""
    return _historique_estimations.copy()


# ---------------------------------------------------------------------------
# Tests rapides (python estimation.py)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    # Résultat fictif minimal pour tester sans le module calcul complet
    resultat_test = {
        "etages": 3,
        "calculs": {
            "dalle":  {"h_mm": 150, "Lx_mm": 4000, "Ly_mm": 5000, "Asx_mm2_m": 400},
            "poutre": {"b": 250, "h_estimee": 500, "L": 5000, "As_mm2": 900, "beton": "C25/30"},
            "poteau": {"b": 300, "h": 300, "As_mm2": 1200},
            "semelle":{"cote_semelle_mm": 1500, "hauteur_mm": 400},
        }
    }

    print("\n=== Estimation standard ===")
    est = estimer_projet(resultat_test, variante="standard")
    print(f"  Total TTC : {est.couts['total_ttc']:>15,.0f} {est.couts['devise']}")
    print(f"  Alertes   : {est.alertes or 'aucune'}")
    print(f"  Répartition : {est.couts['repartition_pct']}")

    print("\n=== Comparaison variantes ===")
    comp = comparer_variantes(resultat_test)
    for v, d in comp.items():
        print(f"  {v:<12} : {d['total_ttc']:>15,.0f} FCFA  ({d['ecart_vs_standard_pct']:+.1f}%)")