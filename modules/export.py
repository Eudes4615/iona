"""
modules/export.py — Projet Compagnon
Menu interactif d'exportation du rapport de calcul.

Formats supportés :
  - PDF  : Note de calcul mise en page (reportlab)
  - JSON : Données brutes du projet (exploitable par d'autres outils)
  - TXT  : Résumé lisible en texte brut
  - XLSX : Tableau quantitatif + estimation (openpyxl)

Usage :
    from modules.export import lancer_export
    lancer_export(dernier_projet, verification, estimation)
"""

from __future__ import annotations
import json
import os
from datetime import datetime
from pathlib import Path


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _horodatage() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M")

def _nom_base(projet: dict) -> str:
    return f"IONA_{projet.get('projet','Projet').replace(' ','_')}_{_horodatage()}"

def _choisir_dossier() -> Path:
    """Demande le dossier de destination à l'ingénieur."""
    print("\n  Dossier de destination :")
    print("  [1] Dossier courant (.)")
    print("  [2] Bureau (~/Desktop)")
    print("  [3] Saisir un chemin personnalisé")
    choix = input("  Votre choix [1] : ").strip() or "1"

    if choix == "2":
        dossier = Path.home() / "Desktop"
    elif choix == "3":
        chemin = input("  Chemin : ").strip()
        dossier = Path(chemin)
    else:
        dossier = Path(".")

    dossier.mkdir(parents=True, exist_ok=True)
    return dossier


# ---------------------------------------------------------------------------
# Export PDF
# ---------------------------------------------------------------------------
def _exporter_pdf(
    projet: dict,
    dossier: Path,
    nom_base: str,
    verification: dict | None,
    estimation,
) -> str:
    from modules.rapport.rapport_pdf import generer_rapport_projet
    # Convertir ResultatEstimation en dict si nécessaire
    if estimation is not None and hasattr(estimation, "to_dict"):
        estimation = estimation.to_dict()
    chemin = generer_rapport_projet(
        projet,
        nom_fichier=f"{nom_base}.pdf",
        verification=verification,
        estimation=estimation,
        dossier_sortie=str(dossier),
    )
    return chemin


# ---------------------------------------------------------------------------
# Export JSON
# ---------------------------------------------------------------------------
def _exporter_json(projet: dict, dossier: Path, nom_base: str) -> str:
    chemin = dossier / f"{nom_base}.json"
    with open(chemin, "w", encoding="utf-8") as f:
        json.dump(projet, f, indent=2, ensure_ascii=False, default=str)
    return str(chemin)


# ---------------------------------------------------------------------------
# Export TXT
# ---------------------------------------------------------------------------
def _exporter_txt(
    projet: dict,
    dossier: Path,
    nom_base: str,
    verification: dict | None,
) -> str:
    chemin = dossier / f"{nom_base}.txt"
    rs  = projet.get("rapport_synthese", {})
    c   = projet.get("calculs", {})

    def _v(d, *keys, df="N/A"):
        for k in keys:
            if not isinstance(d, dict): return df
            d = d.get(k, df)
        return d

    lignes = [
        "=" * 60,
        f"  NOTE DE CALCUL — {projet.get('projet','?')}",
        f"  Générée par IONA le {datetime.now().strftime('%d/%m/%Y à %H:%M')}",
        "=" * 60,
        "",
        f"Étages         : {projet.get('etages','?')}",
        f"Verdict global : {rs.get('verdict_global','?')}",
        "",
        "─" * 60,
        "DESCENTE DE CHARGES",
        "─" * 60,
    ]
    dc = projet.get("descente_charges", {})
    lignes += [
        f"  Surface dalle      : {_v(dc,'dalle','surface_m2')} m²",
        f"  Charge dalle ELU   : {_v(dc,'dalle','total_elu_kN')} kN",
        f"  Charge poutre ELU  : {_v(dc,'poutre','charge_lineique_elu')} kN/m",
        f"  Nu poteau ELU      : {_v(dc,'poteau','Nu_total_kN')} kN",
        "",
    ]

    for elem, label in [("dalle","DALLE"), ("poutre","POUTRE"),
                         ("poteau","POTEAU"), ("semelle","SEMELLE")]:
        e = c.get(elem, {})
        lignes += [
            "─" * 60,
            label,
            "─" * 60,
            f"  Verdict : {e.get('verdict','N/A')}",
        ]
        verifs = e.get("verifications", {})
        for nom, contenu in verifs.items():
            if not isinstance(contenu, dict): continue
            if nom == "ELS_fleche":
                for sous in ("statut_L250","statut_L500"):
                    st = contenu.get(sous,"?")
                    lignes.append(f"    {'✓' if st=='VERT' else '!'} Flèche {'L/250' if '250' in sous else 'L/500'} : {st}")
                continue
            st = contenu.get("statut","?")
            lignes.append(f"    {'✓' if st=='VERT' else '!'} {nom.replace('_',' ')} : {st}")
        lignes.append("")

    if verification and verification.get("alertes"):
        lignes += ["─" * 60, "ALERTES", "─" * 60]
        for a in verification["alertes"]:
            lignes.append(f"  [{a.get('niveau','?')}] {a.get('element','?')} — {a.get('message','')}")
            if a.get("recommandation"):
                lignes.append(f"    → {a['recommandation']}")
        lignes.append(f"\n  Confiance : {verification.get('confiance','?')} (score={verification.get('score','?')})")

    lignes += [
        "",
        "=" * 60,
        "⚠  DOCUMENT GÉNÉRÉ AUTOMATIQUEMENT — VALIDATION INGÉNIEUR REQUISE",
        "=" * 60,
    ]

    with open(chemin, "w", encoding="utf-8") as f:
        f.write("\n".join(lignes))
    return str(chemin)


# ---------------------------------------------------------------------------
# Export XLSX
# ---------------------------------------------------------------------------
def _exporter_xlsx(
    projet: dict,
    dossier: Path,
    nom_base: str,
    estimation,
) -> str:
    try:
        import openpyxl
        from openpyxl.styles import Font, PatternFill, Alignment
    except ImportError:
        return "ERREUR : openpyxl non installé (pip install openpyxl)"

    chemin = dossier / f"{nom_base}.xlsx"
    wb     = openpyxl.Workbook()

    # — Feuille 1 : Synthèse —
    ws1 = wb.active
    ws1.title = "Synthèse"
    titre_font  = Font(bold=True, size=12, color="FFFFFF")
    titre_fill  = PatternFill("solid", fgColor="1A252F")
    header_fill = PatternFill("solid", fgColor="2980B9")
    vert_fill   = PatternFill("solid", fgColor="D5F5E3")
    rouge_fill  = PatternFill("solid", fgColor="FADBD8")
    orange_fill = PatternFill("solid", fgColor="FDEBD0")

    ws1.append(["NOTE DE CALCUL AUTOMATIQUE — IONA"])
    ws1["A1"].font = titre_font
    ws1["A1"].fill = titre_fill
    ws1.append([f"Projet : {projet.get('projet','?')}"])
    ws1.append([f"Date : {datetime.now().strftime('%d/%m/%Y à %H:%M')}"])
    ws1.append([])

    rs = projet.get("rapport_synthese", {})
    ws1.append(["Élément", "Verdict"])
    for cell in ws1[ws1.max_row]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill

    for elem, verdict in rs.get("verdicts", {}).items():
        ws1.append([elem.capitalize(), verdict])
        row  = ws1.max_row
        fill = (vert_fill if "NON" not in verdict and "CONFORME" in verdict
                else rouge_fill if "NON" in verdict else orange_fill)
        ws1[f"B{row}"].fill = fill

    ws1.append([])
    ws1.append(["Verdict global", rs.get("verdict_global","?")])
    ws1.column_dimensions["A"].width = 20
    ws1.column_dimensions["B"].width = 40

    # — Feuille 2 : Quantitatif + Estimation —
    if estimation:
        ws2 = wb.create_sheet("Estimation")
        if hasattr(estimation, "to_dict"):
             estimation = estimation.to_dict()
        q = estimation.get("quantitatif", {})
        e = estimation.get("couts", {})
        dev = e.get("devise", "FCFA") if isinstance(e, dict) else "FCFA"

        ws2.append(["QUANTITATIF ET ESTIMATION FINANCIÈRE"])
        ws2["A1"].font = titre_font
        ws2["A1"].fill = titre_fill
        ws2.append([])

        ws2.append(["Poste", "Quantité", "Unité", f"Prix unitaire ({dev})", f"Coût ({dev})"])
        for cell in ws2[ws2.max_row]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill

        if isinstance(q, dict) and isinstance(e, dict):
            ws2.append(["Béton",
                        q.get("beton",{}).get("total_m3","?"), "m³",
                        e.get("beton",{}).get("prix_unitaire","?"),
                        e.get("beton",{}).get("cout","?")])
            ws2.append(["Acier",
                        q.get("acier",{}).get("total_kg","?"), "kg",
                        e.get("acier",{}).get("prix_unitaire","?"),
                        e.get("acier",{}).get("cout","?")])
            ws2.append(["Coffrage",
                        q.get("coffrage",{}).get("total_m2","?"), "m²",
                        e.get("coffrage",{}).get("prix_unitaire","?"),
                        e.get("coffrage",{}).get("cout","?")])
            ws2.append([])
            ws2.append(["Sous-total matériaux", "", "", "", e.get("sous_total_materiaux","?")])
            ws2.append(["Main d'œuvre",         "", "", "", e.get("main_oeuvre","?")])
            ws2.append(["Transport",             "", "", "", e.get("transport","?")])
            ws2.append(["Divers",                "", "", "", e.get("divers","?")])
            ws2.append(["Total HT",              "", "", "", e.get("total_ht","?")])
            ws2.append(["TVA 18%",               "", "", "", e.get("tva","?")])
            ws2.append(["TOTAL TTC",             "", "", "", e.get("total_ttc","?")])
            # Mise en gras dernière ligne
            for cell in ws2[ws2.max_row]:
                cell.font = Font(bold=True)

        for col in ["A","B","C","D","E"]:
            ws2.column_dimensions[col].width = 22

    wb.save(chemin)
    return str(chemin)


# ---------------------------------------------------------------------------
# Menu principal
# ---------------------------------------------------------------------------
def lancer_export(
    projet: dict,
    verification: dict | None = None,
    estimation=None,
) -> None:
    """
    Affiche un menu interactif et exporte le rapport dans les formats choisis.

    Args:
        projet       : Résultat de chainer_et_calculer().
        verification : Résultat de verifier_projet() (optionnel).
        estimation   : Résultat de estimer_projet() (optionnel).
    """
    print("""
╔══════════════════════════════════════════════╗
║         IONA — EXPORT DU RAPPORT             ║
╠══════════════════════════════════════════════╣
║  Formats disponibles :                       ║
║  [1] PDF   — Note de calcul mise en page     ║
║  [2] JSON  — Données brutes du projet        ║
║  [3] TXT   — Résumé texte brut               ║
║  [4] XLSX  — Tableau quantitatif + coûts     ║
║  [5] Tous les formats                        ║
║  [0] Annuler                                 ║
╚══════════════════════════════════════════════╝""")

    choix = input("  Votre choix : ").strip()
    if choix == "0":
        print("  Export annulé.")
        return

    formats = {
        "1": ["pdf"],
        "2": ["json"],
        "3": ["txt"],
        "4": ["xlsx"],
        "5": ["pdf", "json", "txt", "xlsx"],
    }.get(choix)

    if not formats:
        print("  Choix invalide. Export annulé.")
        return

    dossier  = _choisir_dossier()
    nom_base = _nom_base(projet)
    generes  = []

    print(f"\n  Export en cours vers '{dossier}'...")

    for fmt in formats:
        try:
            if fmt == "pdf":
                chemin = _exporter_pdf(projet, dossier, nom_base, verification, estimation)
            elif fmt == "json":
                chemin = _exporter_json(projet, dossier, nom_base)
            elif fmt == "txt":
                chemin = _exporter_txt(projet, dossier, nom_base, verification)
            elif fmt == "xlsx":
                chemin = _exporter_xlsx(projet, dossier, nom_base, estimation)
            else:
                continue
            generes.append((fmt.upper(), chemin))
            print(f"  ✅ {fmt.upper()} : {chemin}")
        except Exception as ex:
            print(f"  ❌ {fmt.upper()} échoué : {ex}")

    print(f"\n  {len(generes)} fichier(s) exporté(s).")
    if generes:
        print("  Récapitulatif :")
        for fmt, ch in generes:
            print(f"    • {fmt} → {ch}")
    print()