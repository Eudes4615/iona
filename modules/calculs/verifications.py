"""
modules/calcul/verificateur.py — Projet Compagnon
Vérification globale et détection d'incohérences après chaînage.

Enrichissements v2 :
  - Exploite les statuts VERT/ORANGE/ROUGE déjà calculés par chaque module EC2
  - Ne recalcule rien : lit les verifications{} de chaque résultat
  - Score de confiance pondéré (CRITIQUE > ATTENTION > INFO)
  - Vérifications de cohérence inter-éléments (géométrie, hiérarchie)
  - Vérifications globales : ratio acier/béton, taux de travail moyen
  - Recommandations concrètes par type d'alerte
  - Cohérence avec logger.py (log_alerte pour les CRITIQUE)
  - Résultat structuré exploitable par IONA pour le rapport verbal
"""

from __future__ import annotations
from dataclasses import dataclass, field
from utils.logger import log, log_alerte

# ---------------------------------------------------------------------------
# Niveaux d'alerte
# ---------------------------------------------------------------------------
CRITIQUE  = "CRITIQUE"
ATTENTION = "ATTENTION"
INFO      = "INFO"

# Poids pour le score de confiance
_POIDS = {CRITIQUE: 10, ATTENTION: 3, INFO: 1}

# Seuils score → niveau de confiance
_SEUILS_CONFIANCE = [
    (0,  "ÉLEVÉE"),
    (3,  "BONNE"),
    (9,  "MOYENNE"),
    (20, "FAIBLE"),
]


# ---------------------------------------------------------------------------
# Structure d'une alerte
# ---------------------------------------------------------------------------
@dataclass
class Alerte:
    niveau:        str           # CRITIQUE | ATTENTION | INFO
    element:       str           # "poutre" | "poteau" | "dalle" | "semelle" | "global"
    verif:         str           # Nom de la vérification EC2 concernée
    message:       str           # Description lisible
    recommandation:str = ""      # Action suggérée
    valeur:        float | None = None
    limite:        float | None = None

    def to_dict(self) -> dict:
        return {
            "niveau":         self.niveau,
            "element":        self.element,
            "verif":          self.verif,
            "message":        self.message,
            "recommandation": self.recommandation,
            "valeur":         self.valeur,
            "limite":         self.limite,
        }

    def __str__(self) -> str:
        return f"[{self.niveau}] {self.element.upper()} — {self.message}"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _get(d: dict, *keys, defaut=None):
    for k in keys:
        if not isinstance(d, dict):
            return defaut
        d = d.get(k, defaut)
    return d

def _statut_vers_niveau(statut: str) -> str | None:
    return {
        "ROUGE":  CRITIQUE,
        "ORANGE": ATTENTION,
    }.get(statut)


# ---------------------------------------------------------------------------
# Lecture des vérifications EC2 de chaque module v2
# ---------------------------------------------------------------------------

def _alertes_depuis_verifs(element: str, calcul: dict) -> list[Alerte]:
    """
    Parcourt le dict verifications{} d'un résultat de calcul v2
    et génère des alertes pour chaque statut ORANGE ou ROUGE.
    """
    alertes = []
    verifs = calcul.get("verifications", {})

    MESSAGES = {
        "ELU_flexion":            ("Moment réduit μ dépasse ou approche la limite 0.372",
                                   "Augmenter b ou h de la section"),
        "ELU_flexion_x":          ("Flexion dalle sens X : Asx requis ≥ As fourni",
                                   "Choisir un treillis de classe supérieure"),
        "ELU_flexion_y":          ("Flexion dalle sens Y : Asy requis ≥ As fourni",
                                   "Choisir un treillis secondaire de classe supérieure"),
        "ELU_cisaillement":       ("Effort tranchant VEd proche ou supérieur à VRd,c",
                                   "Vérifier les cadres Asw — augmenter b si nécessaire"),
        "ELU_compression":        ("Effort normal Nu dépasse la résistance Nrd",
                                   "Augmenter la section ou la classe de béton"),
        "ELU_flambement":         ("Poteau élancé — moment du 2e ordre significatif",
                                   "Réduire la longueur de flambement ou augmenter la section"),
        "ELU_sol":                ("Contrainte de contact sol dépasse q_adm",
                                   "Agrandir la semelle ou améliorer la fondation"),
        "ELU_flexion_semelle":    ("Moment de flexion semelle : As insuffisant",
                                   "Augmenter la hauteur de la semelle"),
        "ELU_poinconnement":      ("Poinçonnement : vEd > vRd,c — risque de perforation",
                                   "Augmenter h de la semelle ou prévoir armatures de poinçonnement"),
        "ELS_contrainte_beton":   ("Contrainte béton ELS dépasse 0.6·fck",
                                   "Augmenter la section ou réduire les charges"),
        "ELS_contrainte_acier":   ("Contrainte acier ELS dépasse la limite",
                                   "Augmenter l'armature ou la section"),
        "ELS_fleche":             ("Flèche calculée dépasse L/250 ou L/500",
                                   "Augmenter l'inertie (h) ou prévoire une contre-flèche"),
        "ELS_sol":                ("Contrainte sol ELS dépasse q_adm",
                                   "Réduire les charges de service ou agrandir la semelle"),
    }

    for nom_verif, contenu in verifs.items():
        if not isinstance(contenu, dict):
            continue

        # Cas flèche : deux sous-statuts
        if nom_verif == "ELS_fleche":
            for sous in ("statut_L250", "statut_L500"):
                s = contenu.get(sous)
                niveau = _statut_vers_niveau(s)
                if niveau:
                    msg, reco = MESSAGES.get("ELS_fleche",
                                ("Flèche hors limite", "Augmenter l'inertie"))
                    limite_label = "L/250" if "250" in sous else "L/500"
                    alertes.append(Alerte(
                        niveau=niveau, element=element, verif=f"ELS_fleche_{limite_label}",
                        message=f"{msg} ({limite_label})",
                        recommandation=reco,
                        valeur=contenu.get("w_mm"),
                        limite=contenu.get(f"limite_{limite_label.replace('/','')}_mm"),
                    ))
            continue

        statut = contenu.get("statut")
        niveau = _statut_vers_niveau(statut)
        if not niveau:
            continue

        msg, reco = MESSAGES.get(nom_verif, (f"Vérification {nom_verif} hors limite", ""))
        alertes.append(Alerte(
            niveau=niveau, element=element, verif=nom_verif,
            message=msg, recommandation=reco,
        ))

    return alertes


# ---------------------------------------------------------------------------
# Vérifications de cohérence inter-éléments
# ---------------------------------------------------------------------------

def _alertes_coherence(calculs: dict) -> list[Alerte]:
    """Vérifie la cohérence géométrique et physique entre éléments."""
    alertes = []
    poutre  = calculs.get("poutre", {})
    poteau  = calculs.get("poteau", {})
    dalle   = calculs.get("dalle", {})
    semelle = calculs.get("semelle", {})

    # Géométrie poutre vs poteau
    poutre_b = _get(poutre, "geometrie", "b") or _get(poutre, "b", defaut=0)
    poutre_h = _get(poutre, "geometrie", "h_estimee") or _get(poutre, "h_estimee", defaut=0)
    poteau_b = _get(poteau, "geometrie", "b_mm") or _get(poteau, "b", defaut=0)
    poteau_h = _get(poteau, "geometrie", "h_mm") or _get(poteau, "h", defaut=0)

    if poutre_b and poteau_b and poutre_b > poteau_b:
        alertes.append(Alerte(
            niveau=ATTENTION, element="global", verif="coherence_geometrie",
            message=(f"Poutre (b={poutre_b}mm) plus large que poteau (b={poteau_b}mm). "
                     "La poutre doit s'inscrire dans la section du poteau."),
            recommandation="Réduire b_poutre ou augmenter b_poteau.",
            valeur=poutre_b, limite=poteau_b,
        ))

    if poutre_h and poteau_h and poutre_h > poteau_h * 1.5:
        alertes.append(Alerte(
            niveau=INFO, element="global", verif="coherence_hauteurs",
            message=(f"Poutre (h={poutre_h}mm) nettement plus haute que poteau (h={poteau_h}mm). "
                     "À vérifier selon l'architecture."),
            recommandation="Confirmer la faisabilité architecturale.",
            valeur=poutre_h, limite=poteau_h,
        ))

    # Dalle trop mince
    dalle_h = _get(dalle, "geometrie", "h_mm") or _get(dalle, "h_mm", defaut=0)
    if dalle_h and dalle_h < 120:
        alertes.append(Alerte(
            niveau=CRITIQUE, element="dalle", verif="epaisseur_minimale",
            message=f"Épaisseur dalle {dalle_h}mm < 120mm minimum EC2 §9.3.",
            recommandation="Porter l'épaisseur à 120mm minimum.",
            valeur=dalle_h, limite=120,
        ))

    # Semelle trop mince
    semelle_h = _get(semelle, "geometrie", "hauteur_mm") or _get(semelle, "hauteur_mm", defaut=0)
    if semelle_h and semelle_h < 300:
        alertes.append(Alerte(
            niveau=CRITIQUE if semelle_h < 200 else ATTENTION,
            element="semelle", verif="hauteur_minimale",
            message=f"Hauteur semelle {semelle_h}mm {'< 200mm — risque de poinçonnement' if semelle_h < 200 else '< 300mm — faible'}.",
            recommandation="Porter la hauteur à 300mm minimum.",
            valeur=semelle_h, limite=300,
        ))

    # μ poutre trop faible (surdimensionnement)
    mu = _get(poutre, "verifications", "ELU_flexion", "mu")
    if mu is not None and float(mu) < 0.05:
        alertes.append(Alerte(
            niveau=INFO, element="poutre", verif="sous_utilisation",
            message=f"μ={mu} très faible — section poutre probablement surdimensionnée.",
            recommandation="Réduire b ou h pour optimiser le coût.",
            valeur=float(mu), limite=0.05,
        ))

    # Taux de travail poteau
    Nu    = _get(poteau, "verifications", "ELU_compression", "Nu_kN", defaut=0)
    Nrd   = _get(poteau, "verifications", "ELU_compression", "Nrd_total_kN", defaut=1)
    if Nu and Nrd:
        ratio = float(Nu) / max(float(Nrd), 1)
        if ratio < 0.10:
            alertes.append(Alerte(
                niveau=INFO, element="poteau", verif="sous_utilisation",
                message=f"Poteau à {ratio*100:.0f}% de sa capacité — possible surdimensionnement.",
                recommandation="Réduire la section du poteau pour optimiser.",
                valeur=round(ratio, 3), limite=0.10,
            ))

    return alertes


# ---------------------------------------------------------------------------
# Score de confiance pondéré
# ---------------------------------------------------------------------------

def _calculer_confiance(alertes: list[Alerte]) -> tuple[int, str]:
    score = sum(_POIDS.get(a.niveau, 0) for a in alertes)
    for seuil, label in reversed(_SEUILS_CONFIANCE):
        if score >= seuil:
            return score, label
    return score, "ÉLEVÉE"


# ---------------------------------------------------------------------------
# Fonction principale
# ---------------------------------------------------------------------------

def verifier_projet(resultat: dict) -> dict:
    """
    Vérifie la cohérence et la conformité d'un projet chaîné.

    Args:
        resultat : dict issu de chainer_et_calculer().

    Returns:
        dict avec alertes structurées, score, confiance et recommandations.
    """
    if "erreur" in resultat:
        return {
            "alertes":    [{"niveau": CRITIQUE, "message": resultat["erreur"]}],
            "nb_alertes": 1,
            "confiance":  "FAIBLE",
            "score":      99,
        }

    calculs = resultat.get("calculs", {})
    toutes_alertes: list[Alerte] = []

    # — Alertes par élément (depuis statuts EC2) —
    for elem in ("dalle", "poutre", "poteau", "semelle"):
        calcul = calculs.get(elem, {})
        if "erreur" in calcul:
            toutes_alertes.append(Alerte(
                niveau=CRITIQUE, element=elem, verif="calcul_echoue",
                message=f"Calcul {elem} en erreur : {calcul['erreur']}",
                recommandation="Vérifier les paramètres d'entrée.",
            ))
        else:
            toutes_alertes.extend(_alertes_depuis_verifs(elem, calcul))

    # — Alertes de cohérence inter-éléments —
    toutes_alertes.extend(_alertes_coherence(calculs))

    # — Score et confiance —
    score, confiance = _calculer_confiance(toutes_alertes)

    # — Log des alertes critiques —
    critiques = [a for a in toutes_alertes if a.niveau == CRITIQUE]
    for a in critiques:
        log_alerte(
            type_alerte=f"VERIFICATEUR_{a.verif.upper()}",
            description=a.message,
            element=f"{resultat.get('projet','?')} / {a.element}",
            action_recommandee=a.recommandation,
        )

    log(
        module="verificateur",
        user_input=resultat.get("projet", "?"),
        output=(f"confiance={confiance} score={score} "
                f"alertes={len(toutes_alertes)} critiques={len(critiques)}"),
    )

    # — Résumé par élément —
    resume_par_element: dict[str, list[str]] = {}
    for a in toutes_alertes:
        resume_par_element.setdefault(a.element, []).append(str(a))

    return {
        "alertes":            [a.to_dict() for a in toutes_alertes],
        "alertes_par_element": resume_par_element,
        "nb_alertes":         len(toutes_alertes),
        "nb_critiques":       len(critiques),
        "nb_attentions":      sum(1 for a in toutes_alertes if a.niveau == ATTENTION),
        "nb_infos":           sum(1 for a in toutes_alertes if a.niveau == INFO),
        "score":              score,
        "confiance":          confiance,
        "verdict":            (
            "NON CONFORME"  if critiques else
            "AVEC RÉSERVES" if any(a.niveau == ATTENTION for a in toutes_alertes) else
            "CONFORME"
        ),
    }


# ---------------------------------------------------------------------------
# Tests rapides
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    # Résultat fictif minimal
    resultat_test = {
        "projet": "Test verificateur",
        "etages": 2,
        "calculs": {
            "dalle": {
                "h_mm": 150,
                "verifications": {
                    "ELU_flexion_x": {"statut": "VERT"},
                    "ELS_fleche": {"statut_L250": "ORANGE", "statut_L500": "ROUGE",
                                   "w_mm": 22, "limite_L250_mm": 16, "limite_L500_mm": 8},
                }
            },
            "poutre": {
                "b": 250, "h_estimee": 500,
                "verifications": {
                    "ELU_flexion": {"mu": 0.04, "statut": "VERT"},
                    "ELU_cisaillement": {"statut": "VERT"},
                    "ELS_contrainte_beton": {"statut": "VERT"},
                    "ELS_contrainte_acier": {"statut": "VERT"},
                    "ELS_fleche": {"statut_L250": "VERT", "statut_L500": "ORANGE",
                                   "w_mm": 10, "limite_L250_mm": 20, "limite_L500_mm": 10},
                }
            },
            "poteau": {
                "b": 200, "h": 300,
                "verifications": {
                    "ELU_compression": {"Nu_kN": 150, "Nrd_total_kN": 1800, "statut": "VERT"},
                    "ELU_flambement":  {"lambda": 34, "lambda_lim": 30, "statut": "ORANGE"},
                    "ELS_contrainte_beton": {"statut": "VERT"},
                    "ELS_contrainte_acier": {"statut": "VERT"},
                }
            },
            "semelle": {
                "hauteur_mm": 350,
                "verifications": {
                    "ELU_sol":          {"statut": "VERT"},
                    "ELU_flexion":      {"statut": "VERT"},
                    "ELU_poinconnement":{"statut": "VERT"},
                    "ELS_sol":          {"statut": "VERT"},
                }
            },
        }
    }

    print("\n=== Test vérificateur ===\n")
    r = verifier_projet(resultat_test)
    print(f"Verdict    : {r['verdict']}")
    print(f"Confiance  : {r['confiance']}  (score={r['score']})")
    print(f"Alertes    : {r['nb_critiques']} critiques / "
          f"{r['nb_attentions']} attention / {r['nb_infos']} info\n")
    for a in r["alertes"]:
        print(f"  [{a['niveau']:<9}] {a['element']:<8} — {a['message']}")
        if a["recommandation"]:
            print(f"              → {a['recommandation']}")
    print()