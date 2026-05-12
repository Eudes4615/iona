"""
modules/rapport/rapport_pdf.py — Projet Compagnon
Génération de note de calcul PDF professionnelle avec cheminement RDM.
"""

from __future__ import annotations
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    PageBreak, HRFlowable, Preformatted,
)

# ---------------------------------------------------------------------------
# Palette couleurs
# ---------------------------------------------------------------------------
C_VERT  = colors.HexColor("#27AE60")
C_ORANGE= colors.HexColor("#F39C12")
C_ROUGE = colors.HexColor("#E74C3C")
C_BLEU  = colors.HexColor("#2980B9")
C_GRIS  = colors.HexColor("#7F8C8D")
C_FOND  = colors.HexColor("#F2F3F4")
C_TITRE = colors.HexColor("#1A252F")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _val(d: Any, *keys, defaut="N/A") -> Any:
    for k in keys:
        if not isinstance(d, dict):
            return defaut
        d = d.get(k, defaut)
    return d

def _fmt(v: Any, suffixe: str = "") -> str:
    if v == "N/A" or v is None:
        return "N/A"
    return f"{v}{suffixe}"

def _couleur_verdict(verdict: str) -> colors.Color:
    v = str(verdict).upper()
    if "NON CONFORME" in v:
        return C_ROUGE
    if "PROCHE" in v or "SURVEILLER" in v:
        return C_ORANGE
    return C_VERT

def _icone_statut(statut: str) -> str:
    return {"ROUGE": "NON CONF.", "ORANGE": "LIMITE", "VERT": "OK"}.get(
        str(statut).upper(), "-"
    )

# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------
def _build_styles() -> dict:
    base = getSampleStyleSheet()
    s = {}
    s["titre_page"] = ParagraphStyle("titre_page", parent=base["Title"],
        fontSize=22, textColor=C_TITRE, spaceAfter=6, alignment=TA_CENTER)
    s["sous_titre"] = ParagraphStyle("sous_titre", parent=base["Normal"],
        fontSize=11, textColor=C_GRIS, spaceAfter=4, alignment=TA_CENTER)
    s["section"] = ParagraphStyle("section", parent=base["Heading1"],
        fontSize=12, textColor=colors.white, backColor=C_TITRE,
        spaceBefore=12, spaceAfter=6, leftIndent=6)
    s["sous_section"] = ParagraphStyle("sous_section", parent=base["Heading2"],
        fontSize=10, textColor=C_TITRE, spaceBefore=8, spaceAfter=4)
    s["normal"] = ParagraphStyle("normal", parent=base["Normal"],
        fontSize=9, spaceAfter=2)
    s["disclaimer"] = ParagraphStyle("disclaimer", parent=base["Normal"],
        fontSize=8, textColor=C_ROUGE, alignment=TA_CENTER, spaceBefore=6)
    s["note"] = ParagraphStyle("note", parent=base["Normal"],
        fontSize=8, textColor=C_GRIS, alignment=TA_CENTER)
    s["rdm"] = ParagraphStyle("rdm", parent=base["Normal"],
        fontName="Courier", fontSize=7.5, leading=11,
        backColor=colors.HexColor("#F8F9FA"), leftIndent=6, rightIndent=6)
    s["alerte"] = ParagraphStyle("alerte", parent=base["Normal"],
        fontSize=7.5, leading=10)
    return s

# ---------------------------------------------------------------------------
# Tableau vérifications EC2
# ---------------------------------------------------------------------------
def _tableau_verifs(verifs: dict, styles: dict):
    if not verifs:
        return None

    LABELS = {
        "ELU_flexion":          "ELU Flexion (μ)",
        "ELU_flexion_x":        "ELU Flexion X (dalle)",
        "ELU_flexion_y":        "ELU Flexion Y (dalle)",
        "ELU_cisaillement":     "ELU Cisaillement",
        "ELU_compression":      "ELU Compression",
        "ELU_flambement":       "ELU Flambement (λ)",
        "ELU_excentricite":     "ELU Excentricité",
        "ELU_sol":              "ELU Contrainte sol",
        "ELU_poinconnement":    "ELU Poinçonnement",
        "ELS_contrainte_beton": "ELS σ béton",
        "ELS_contrainte_acier": "ELS σ acier",
        "ELS_fleche":           "ELS Flèche",
        "ELS_sol":              "ELS Sol (service)",
    }

    donnees = [["Vérification", "Résultat", "Statut"]]
    for nom, contenu in verifs.items():
        if not isinstance(contenu, dict):
            continue
        if nom == "ELS_fleche":
            for sous, limite in [("statut_L250","L/250"),("statut_L500","L/500")]:
                st  = contenu.get(sous, "N/A")
                w   = contenu.get("w_mm", "?")
                lim = contenu.get(f"limite_{limite.replace('/','')}_mm", "?")
                donnees.append([f"ELS Flèche ({limite})", f"w={w}mm / lim={lim}mm", _icone_statut(st)])
            continue
        statut = contenu.get("statut", "N/A")
        valeur = ""
        if "mu" in contenu:
            valeur = f"μ={contenu['mu']}"
        elif "Ved_kN" in contenu:
            valeur = f"VEd={contenu['Ved_kN']}kN / VRdc={contenu.get('vRdc_kN','?')}kN"
        elif "sigma_c_MPa" in contenu:
            valeur = f"σc={contenu['sigma_c_MPa']}MPa / lim={contenu.get('sigma_c_max_MPa','?')}MPa"
        elif "sigma_s_MPa" in contenu:
            valeur = f"σs={contenu['sigma_s_MPa']}MPa / lim={contenu.get('sigma_s_max_MPa','?')}MPa"
        elif "Nu_kN" in contenu:
            valeur = f"Nu={contenu['Nu_kN']}kN / Nrd={contenu.get('Nrd_total_kN','?')}kN"
        elif "lambda" in contenu:
            valeur = f"λ={contenu['lambda']} / lim={contenu.get('lambda_lim','?')}"
        elif "sigma_sol_kPa" in contenu:
            valeur = f"σsol={contenu['sigma_sol_kPa']}kPa / q_adm={contenu.get('q_sol_adm_kPa','?')}kPa"
        elif "vEd_kN_m" in contenu:
            valeur = f"vEd={contenu['vEd_kN_m']}kN/m / vRdc={contenu.get('vRdc_kN_m','?')}kN/m"
        donnees.append([LABELS.get(nom, nom), valeur, _icone_statut(statut)])

    if len(donnees) <= 1:
        return None

    style = [
        ("BACKGROUND",  (0,0),(-1,0), C_TITRE),
        ("TEXTCOLOR",   (0,0),(-1,0), colors.white),
        ("FONTNAME",    (0,0),(-1,0), "Helvetica-Bold"),
        ("FONTSIZE",    (0,0),(-1,-1), 8),
        ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white, C_FOND]),
        ("GRID",        (0,0),(-1,-1), 0.3, C_GRIS),
        ("VALIGN",      (0,0),(-1,-1), "MIDDLE"),
        ("TOPPADDING",  (0,0),(-1,-1), 3),
        ("BOTTOMPADDING",(0,0),(-1,-1), 3),
    ]
    for i, row in enumerate(donnees[1:], start=1):
        st_txt = row[2]
        c = C_VERT if st_txt=="OK" else C_ORANGE if st_txt=="LIMITE" else C_ROUGE if st_txt=="NON CONF." else C_GRIS
        style += [("TEXTCOLOR",(2,i),(2,i),c), ("FONTNAME",(2,i),(2,i),"Helvetica-Bold")]

    return Table(donnees, colWidths=[6*cm, 8*cm, 2.5*cm], style=TableStyle(style))

# ---------------------------------------------------------------------------
# Tableau synthèse verdicts
# ---------------------------------------------------------------------------
def _tableau_synthese(verdicts: dict, styles: dict) -> Table:
    LABELS = {"dalle":"Dalle","poutre":"Poutre","poteau":"Poteau","semelle":"Semelle"}
    donnees = [["Élément", "Verdict"]]
    for elem, verdict in verdicts.items():
        donnees.append([LABELS.get(elem, elem), verdict])
    style = [
        ("BACKGROUND",  (0,0),(-1,0), C_TITRE),
        ("TEXTCOLOR",   (0,0),(-1,0), colors.white),
        ("FONTNAME",    (0,0),(-1,0), "Helvetica-Bold"),
        ("FONTSIZE",    (0,0),(-1,-1), 9),
        ("GRID",        (0,0),(-1,-1), 0.3, C_GRIS),
        ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white, C_FOND]),
        ("TOPPADDING",  (0,0),(-1,-1), 4),
        ("BOTTOMPADDING",(0,0),(-1,-1), 4),
    ]
    for i, (elem, verdict) in enumerate(verdicts.items(), start=1):
        c = _couleur_verdict(verdict)
        style += [("TEXTCOLOR",(1,i),(1,i),c), ("FONTNAME",(1,i),(1,i),"Helvetica-Bold")]
    return Table(donnees, colWidths=[5*cm, 11.5*cm], style=TableStyle(style))

# ---------------------------------------------------------------------------
# Générateur principal
# ---------------------------------------------------------------------------
def generer_rapport_projet(
    resultat: dict,
    nom_fichier: str | None = None,
    verification: dict | None = None,
    estimation=None,
    dossier_sortie: str = ".",
) -> str:

    from core.explications import (
        generer_explication_dalle, generer_explication_poutre,
        generer_explication_poteau, generer_explication_semelle,
    )
    FN_RDM = {
        "dalle":   generer_explication_dalle,
        "poutre":  generer_explication_poutre,
        "poteau":  generer_explication_poteau,
        "semelle": generer_explication_semelle,
    }

    # Normaliser estimation en dict si c'est une dataclass
    if estimation is not None and hasattr(estimation, "to_dict"):
        estimation = estimation.to_dict()

    nom_projet  = resultat.get("projet", "Projet")
    horodatage  = datetime.now().strftime("%Y%m%d_%H%M")
    nom_fichier = nom_fichier or f"IONA_{nom_projet.replace(' ','_')}_{horodatage}.pdf"
    chemin      = str(Path(dossier_sortie) / nom_fichier)
    styles      = _build_styles()
    story       = []

    doc = SimpleDocTemplate(
        chemin, pagesize=A4,
        rightMargin=2*cm, leftMargin=2*cm,
        topMargin=2.5*cm, bottomMargin=2.5*cm,
        title=f"Note de calcul — {nom_projet}",
        author="IONA — Assistant IA Génie Civil",
    )

    # ── Page de garde ────────────────────────────────────────────────────────
    story.append(Spacer(1, 2*cm))
    story.append(Paragraph("NOTE DE CALCUL AUTOMATIQUE", styles["sous_titre"]))
    story.append(Paragraph(nom_projet, styles["titre_page"]))
    story.append(Spacer(1, 0.5*cm))
    story.append(HRFlowable(width="100%", thickness=2, color=C_TITRE))
    story.append(Spacer(1, 0.4*cm))

    meta = [
        ["Générée par",     "IONA — Assistant IA Génie Civil"],
        ["Date",            datetime.now().strftime("%d/%m/%Y à %H:%M")],
        ["Nombre d'étages", str(resultat.get("etages","N/A"))],
        ["Norme",           "EN 1992-1-1 (Eurocode 2) + EN 1993-1-1"],
        ["Version calcul",  _val(resultat,"calculs","poutre","version", defaut="EC2-ELU-ELS-v2.0")],
    ]
    t_meta = Table(meta, colWidths=[5*cm, 11.5*cm])
    t_meta.setStyle(TableStyle([
        ("FONTSIZE",  (0,0),(-1,-1), 9),
        ("FONTNAME",  (0,0),(0,-1),  "Helvetica-Bold"),
        ("TEXTCOLOR", (0,0),(0,-1),  C_TITRE),
        ("ROWBACKGROUNDS",(0,0),(-1,-1),[colors.white, C_FOND]),
        ("TOPPADDING",(0,0),(-1,-1), 4),
        ("BOTTOMPADDING",(0,0),(-1,-1), 4),
        ("GRID",      (0,0),(-1,-1), 0.3, C_GRIS),
    ]))
    story.append(t_meta)
    story.append(Spacer(1, 1*cm))

    rapport  = resultat.get("rapport_synthese", {})
    verdicts = rapport.get("verdicts", {})
    if verdicts:
        story.append(Paragraph("Synthèse des vérifications", styles["sous_section"]))
        story.append(_tableau_synthese(verdicts, styles))
        story.append(Spacer(1, 0.3*cm))
        vg = rapport.get("verdict_global","N/A")
        couleur_vg = "green" if "CONFORME" in vg and "NON" not in vg else "red"
        story.append(Paragraph(
            f"<b>Verdict global : <font color='{couleur_vg}'>{vg}</font></b>",
            styles["normal"]
        ))

    story.append(PageBreak())

    # ── 1. Descente de charges ───────────────────────────────────────────────
    story.append(Paragraph("1. Descente de charges", styles["section"]))
    dc = resultat.get("descente_charges", {})
    dc_data = [
        ["Grandeur", "Valeur"],
        ["Surface dalle",            _fmt(_val(dc,"dalle","surface_m2"), " m²")],
        ["Charge totale dalle ELS",  _fmt(_val(dc,"dalle","total_els_kN"), " kN")],
        ["Charge totale dalle ELU",  _fmt(_val(dc,"dalle","total_elu_kN"), " kN")],
        ["Charge linéique poutre ELS",_fmt(_val(dc,"poutre","charge_lineique_els"), " kN/m")],
        ["Charge linéique poutre ELU",_fmt(_val(dc,"poutre","charge_lineique_elu"), " kN/m")],
        ["Réaction d'appui ELS",     _fmt(_val(dc,"reaction_appui","R_els_kN"), " kN")],
        ["Réaction d'appui ELU",     _fmt(_val(dc,"reaction_appui","R_elu_kN"), " kN")],
        ["Nu poteau (ELU total)",    _fmt(_val(dc,"poteau","Nu_total_kN"), " kN")],
        ["Ns poteau (ELS total)",    _fmt(_val(dc,"poteau","Ns_total_kN"), " kN")],
    ]
    t = Table(dc_data, colWidths=[9*cm, 7.5*cm])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0,0),(-1,0), C_BLEU),
        ("TEXTCOLOR",  (0,0),(-1,0), colors.white),
        ("FONTNAME",   (0,0),(-1,0), "Helvetica-Bold"),
        ("FONTSIZE",   (0,0),(-1,-1), 9),
        ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white, C_FOND]),
        ("GRID",       (0,0),(-1,-1), 0.3, C_GRIS),
        ("TOPPADDING", (0,0),(-1,-1), 3),
        ("BOTTOMPADDING",(0,0),(-1,-1), 3),
    ]))
    story.append(t)
    story.append(Spacer(1, 0.5*cm))

    # ── 2-5. Éléments structurels ────────────────────────────────────────────
    c = resultat.get("calculs", {})
    ELEMENTS = [
        ("2. Dalle", "dalle", [
            ("Portée Lx × Ly",  lambda e: f"{_val(e,'Lx_mm')} × {_val(e,'Ly_mm')} mm"),
            ("Épaisseur h",     lambda e: _fmt(_val(e,"h_mm"), " mm")),
            ("Charge q ELU",    lambda e: _fmt(_val(e,"q_elu_kN_m2"), " kN/m²")),
            ("Moment Mx",       lambda e: _fmt(_val(e,"Mx_kN_m"), " kN·m/m")),
            ("Moment My",       lambda e: _fmt(_val(e,"My_kN_m"), " kN·m/m")),
            ("Asx (fourni)",    lambda e: _fmt(_val(e,"Asx_mm2_m"), " mm²/m")),
            ("Treillis X",      lambda e: str(_val(e,"choix_treillis"))),
            ("Béton",           lambda e: str(_val(e,"beton"))),
        ]),
        ("3. Poutre", "poutre", [
            ("Portée L",        lambda e: _fmt(_val(e,"geometrie","L_mm"), " mm")),
            ("Section b × h",   lambda e: f"{_val(e,'geometrie','b')} × {_val(e,'geometrie','h_estimee')} mm"),
            ("Charge G",        lambda e: _fmt(_val(e,"charges","G_kNm"), " kN/m")),
            ("Charge Q",        lambda e: _fmt(_val(e,"charges","Q_kNm"), " kN/m")),
            ("Poids propre",    lambda e: _fmt(_val(e,"charges","pp_kNm"), " kN/m")),
            ("Moment MEd",      lambda e: _fmt(_val(e,"verifications","ELU_flexion","Med_kNm"), " kN·m")),
            ("Moment réduit μ", lambda e: str(_val(e,"verifications","ELU_flexion","mu"))),
            ("As requis",       lambda e: _fmt(_val(e,"armatures_longitudinales","As_requis_mm2"), " mm²")),
            ("As min",          lambda e: _fmt(_val(e,"armatures_longitudinales","As_min_mm2"), " mm²")),
            ("Ferraillage",     lambda e: str(_val(e,"armatures_longitudinales","choix","notation"))),
            ("Cadres",          lambda e: str(_val(e,"armatures_transversales","notation"))),
            ("Béton / Acier",   lambda e: f"{_val(e,'materiaux','beton')} / {_val(e,'materiaux','acier')}"),
            ("fck / fcd",       lambda e: f"{_val(e,'materiaux','fck')} / {_val(e,'materiaux','fcd')} MPa"),
        ]),
        ("4. Poteau", "poteau", [
            ("Section b × h",       lambda e: f"{_val(e,'geometrie','b_mm')} × {_val(e,'geometrie','h_mm')} mm"),
            ("Longueur flambement", lambda e: _fmt(_val(e,"geometrie","l0_mm"), " mm")),
            ("Effort Nu",           lambda e: _fmt(_val(e,"Nu_kN"), " kN")),
            ("Nrd béton seul",      lambda e: _fmt(_val(e,"Nrd_beton_kN"), " kN")),
            ("Élancement λ",        lambda e: str(_val(e,"verifications","ELU_flambement","lambda"))),
            ("As requis",           lambda e: _fmt(_val(e,"armatures_longitudinales","As_requis_mm2"), " mm²")),
            ("Ferraillage",         lambda e: str(_val(e,"choix_barres"))),
            ("Cadres",              lambda e: str(_val(e,"armatures_transversales","notation"))),
            ("Béton",               lambda e: str(_val(e,"beton"))),
        ]),
        ("5. Semelle", "semelle", [
            ("Charge Nu",           lambda e: _fmt(_val(e,"Nu_kN"), " kN")),
            ("Contrainte sol adm",  lambda e: _fmt(_val(e,"q_sol_kPa"), " kPa")),
            ("Surface nécessaire",  lambda e: _fmt(_val(e,"geometrie","S_fournie_m2"), " m²")),
            ("Côté semelle",        lambda e: _fmt(_val(e,"cote_semelle_mm"), " mm")),
            ("Hauteur",             lambda e: _fmt(_val(e,"hauteur_mm"), " mm")),
            ("As requis (sens x)",  lambda e: _fmt(_val(e,"armatures","sens_x","As_fourni_mm2_m"), " mm²/m")),
            ("Ferraillage sens x",  lambda e: str(_val(e,"armatures","sens_x","notation"))),
            ("Béton",               lambda e: str(_val(e,"beton"))),
        ]),
    ]

    def _normaliser_poutre(p: dict) -> dict:
        if p.get("geometrie"):
            # Vérifier que les charges ne sont pas toutes à 0
            charges = p.get("charges", {})
            if charges.get("G_kNm", 0) == 0 and charges.get("Q_kNm", 0) == 0:
                # Reconstruire depuis les clés alternatives
                p["charges"] = {
                    "G_kNm":  p.get("G_kNm", charges.get("G_kNm", 0)),
                    "Q_kNm":  p.get("Q_kNm", charges.get("Q_kNm", 0)),
                    "pp_kNm": p.get("pp_kNm", charges.get("pp_kNm", 0)),
                }
            # Vérifier matériaux
            mat = p.get("materiaux", {})
            if mat.get("fck") is None:
                p["materiaux"] = {
                    "beton": p.get("beton", mat.get("beton")),
                    "acier": p.get("acier", mat.get("acier", "B500B")),
                    "fck":   p.get("fck",   mat.get("fck")),
                    "fcd":   p.get("fcd",   mat.get("fcd")),
                    "fyd":   p.get("fyd",   mat.get("fyd")),
                    "Ecm":   p.get("Ecm",   mat.get("Ecm")),
                }
            return p
        # Ancienne structure à plat
        return {
            "geometrie": {
                "L_mm":      p.get("L", p.get("L_mm")),
                "b":         p.get("b"),
                "h_estimee": p.get("h_estimee"),
                "d":         p.get("d"),
            },
            "materiaux": {
                "beton": p.get("beton"),
                "acier": p.get("acier", "B500B"),
                "fck":   p.get("fck"),
                "fcd":   p.get("fcd"),
                "fyd":   p.get("fyd"),
                "Ecm":   p.get("Ecm"),
            },
            "charges": {
                "G_kNm":  p.get("G_kNm", 0),
                "Q_kNm":  p.get("Q_kNm", 0),
                "pp_kNm": p.get("pp_kNm", 0),
            },
            "armatures_longitudinales": {
                "As_requis_mm2": p.get("As_mm2"),
                "As_min_mm2":    p.get("As_min_mm2"),
                "choix":         {"notation": p.get("choix_barres")},
                "As_mm2":        p.get("As_mm2"),
            },
            "armatures_transversales": {"notation": p.get("cadres")},
            "verifications":  p.get("verifications", {}),
            "verdict":        p.get("verdict"),
        }

    for titre, cle, champs in ELEMENTS:
        story.append(Paragraph(titre, styles["section"]))
        elem = c.get(cle, {})
        if cle == "poutre":
            elem = _normaliser_poutre(elem)
            print(f"DEBUG PDF poutre charges: {elem.get('charges')}")
            print(f"DEBUG PDF poutre geo: {elem.get('geometrie')}")
            print(f"DEBUG PDF poutre mat: {elem.get('materiaux')}")

        if "erreur" in elem:
            story.append(Paragraph(f"Erreur : {elem['erreur']}", styles["normal"]))
            story.append(Spacer(1, 0.3*cm))
            continue

        # Tableau paramètres
        rows = [["Paramètre", "Valeur"]]
        for label, fn in champs:
            try:
                rows.append([label, fn(elem)])
            except Exception:
                rows.append([label, "N/A"])

        t = Table(rows, colWidths=[7*cm, 9.5*cm])
        t.setStyle(TableStyle([
            ("BACKGROUND", (0,0),(-1,0), C_BLEU),
            ("TEXTCOLOR",  (0,0),(-1,0), colors.white),
            ("FONTNAME",   (0,0),(-1,0), "Helvetica-Bold"),
            ("FONTSIZE",   (0,0),(-1,-1), 9),
            ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white, C_FOND]),
            ("GRID",       (0,0),(-1,-1), 0.3, C_GRIS),
            ("TOPPADDING", (0,0),(-1,-1), 3),
            ("BOTTOMPADDING",(0,0),(-1,-1), 3),
        ]))
        story.append(t)
        story.append(Spacer(1, 0.3*cm))

        # Vérifications EC2
        t_verifs = _tableau_verifs(elem.get("verifications", {}), styles)
        if t_verifs:
            story.append(Paragraph("Vérifications EC2", styles["sous_section"]))
            story.append(t_verifs)
            story.append(Spacer(1, 0.2*cm))

        # Cheminement détaillé RDM
        fn_rdm = FN_RDM.get(cle)
        if fn_rdm:
            try:
                texte = fn_rdm(elem)
                story.append(Paragraph("Détail des calculs", styles["sous_section"]))
                story.append(Preformatted(texte, styles["rdm"]))
                story.append(Spacer(1, 0.2*cm))
            except Exception as ex:
                story.append(Paragraph(f"Détail indisponible : {ex}", styles["normal"]))

        # Verdict
        verdict = elem.get("verdict", "N/A")
        c_v     = _couleur_verdict(verdict)
        couleur = "green" if c_v == C_VERT else "orange" if c_v == C_ORANGE else "red"
        story.append(Paragraph(
            f"<b>Verdict : <font color='{couleur}'>{verdict}</font></b>",
            styles["normal"]
        ))
        story.append(Spacer(1, 0.5*cm))

    # ── 6. Alertes ───────────────────────────────────────────────────────────
    if verification and verification.get("nb_alertes", 0) > 0:
        story.append(PageBreak())
        story.append(Paragraph("6. Alertes et recommandations", styles["section"]))

        alertes_data = [["Niveau", "Élément", "Message", "Recommandation"]]
        for a in verification.get("alertes", []):
            alertes_data.append([
                Paragraph(a.get("niveau",""),         styles["alerte"]),
                Paragraph(a.get("element",""),        styles["alerte"]),
                Paragraph(a.get("message",""),        styles["alerte"]),
                Paragraph(a.get("recommandation",""), styles["alerte"]),
            ])

        if len(alertes_data) > 1:
            t = Table(alertes_data, colWidths=[2*cm, 2.5*cm, 7*cm, 5*cm])
            style_al = [
                ("BACKGROUND",  (0,0),(-1,0), C_TITRE),
                ("TEXTCOLOR",   (0,0),(-1,0), colors.white),
                ("FONTNAME",    (0,0),(-1,0), "Helvetica-Bold"),
                ("FONTSIZE",    (0,0),(-1,-1), 7.5),
                ("GRID",        (0,0),(-1,-1), 0.3, C_GRIS),
                ("VALIGN",      (0,0),(-1,-1), "TOP"),
                ("TOPPADDING",  (0,0),(-1,-1), 3),
                ("BOTTOMPADDING",(0,0),(-1,-1), 3),
                ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white, C_FOND]),
            ]
            for i, a in enumerate(verification.get("alertes",[]), start=1):
                niv = a.get("niveau","")
                c_n = C_ROUGE if niv=="CRITIQUE" else C_ORANGE if niv=="ATTENTION" else C_GRIS
                style_al += [("TEXTCOLOR",(0,i),(0,i),c_n),("FONTNAME",(0,i),(0,i),"Helvetica-Bold")]
            t.setStyle(TableStyle(style_al))
            story.append(t)

        story.append(Spacer(1, 0.3*cm))
        story.append(Paragraph(
            f"Score de confiance : <b>{verification.get('confiance','N/A')}</b> "
            f"(score={verification.get('score','N/A')})",
            styles["normal"]
        ))

    # ── 7. Estimation financière ─────────────────────────────────────────────
    if estimation:
        story.append(PageBreak())
        story.append(Paragraph("7. Estimation financière", styles["section"]))
        couts    = estimation.get("couts", {}) if isinstance(estimation, dict) else {}
        devise   = couts.get("devise","FCFA")
        variante = estimation.get("meta",{}).get("variante","standard") if isinstance(estimation,dict) else "standard"

        est_data = [
            ["Poste", f"Coût ({devise})"],
            ["Béton",         f"{_val(couts,'beton','cout'):,.0f}"],
            ["Acier",         f"{_val(couts,'acier','cout'):,.0f}"],
            ["Coffrage",      f"{_val(couts,'coffrage','cout'):,.0f}"],
            ["Sous-total matériaux", f"{couts.get('sous_total_materiaux',0):,.0f}"],
            ["Main d'œuvre",  f"{couts.get('main_oeuvre',0):,.0f}"],
            ["Transport",     f"{couts.get('transport',0):,.0f}"],
            ["Divers",        f"{couts.get('divers',0):,.0f}"],
            ["Total HT",      f"{couts.get('total_ht',0):,.0f}"],
            ["TVA (18%)",     f"{couts.get('tva',0):,.0f}"],
            ["TOTAL TTC",     f"{couts.get('total_ttc',0):,.0f}"],
        ]
        t = Table(est_data, colWidths=[9*cm, 7.5*cm])
        t.setStyle(TableStyle([
            ("BACKGROUND", (0,0),(-1,0), C_BLEU),
            ("TEXTCOLOR",  (0,0),(-1,0), colors.white),
            ("FONTNAME",   (0,0),(-1,0), "Helvetica-Bold"),
            ("FONTSIZE",   (0,0),(-1,-1), 9),
            ("GRID",       (0,0),(-1,-1), 0.3, C_GRIS),
            ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white, C_FOND]),
            ("TOPPADDING", (0,0),(-1,-1), 3),
            ("BOTTOMPADDING",(0,0),(-1,-1), 3),
            ("FONTNAME",   (0,-1),(-1,-1), "Helvetica-Bold"),
            ("BACKGROUND", (0,-1),(-1,-1), C_FOND),
        ]))
        story.append(t)
        story.append(Paragraph(
            f"Variante : {variante} — Zone : Bénin",
            styles["note"]
        ))

    # ── Disclaimer ───────────────────────────────────────────────────────────
    story.append(Spacer(1, 1*cm))
    story.append(HRFlowable(width="100%", thickness=1, color=C_ROUGE))
    story.append(Spacer(1, 0.2*cm))
    story.append(Paragraph(
        "DOCUMENT GÉNÉRÉ AUTOMATIQUEMENT PAR IONA — À USAGE PRÉLIMINAIRE UNIQUEMENT",
        styles["disclaimer"]
    ))
    story.append(Paragraph(
        "La validation par un ingénieur qualifié est obligatoire avant toute exécution. "
        "L'ingénieur reste seul responsable juridiquement de la note de calcul finale. "
        "IONA ne remplace pas le jugement professionnel.",
        styles["disclaimer"]
    ))

    doc.build(story)
    return chemin