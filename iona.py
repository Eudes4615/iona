"""
main.py — Projet Compagnon
Point d'entrée principal de IONA — Assistant IA Génie Civil.

Enrichissements v2 :
  - Cohérence totale avec tous les modules v2
  - router() retourne DecisionRoutage (dataclass) — pas une string
  - repondre_avec_rag() retourne un dict structuré — pas None
  - estimer_projet() retourne ResultatEstimation (dataclass)
  - Memory manager intégré (mémoire longue persistante)
  - !detail branché sur explications.py v2 (ELU+ELS+cisaillement)
  - !rapport génère le PDF via rapport_pdf.py (reportlab)
  - !estime supporte les variantes économique/standard/premium
  - !verif : rapport du vérificateur seul
  - Gestion propre des erreurs dans chaque commande
  - Bug corrigé : !detail était dans le bloc else du routeur
  - Indentation corrigée partout
"""

import json
import os
import re
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# Imports modules v2
# ---------------------------------------------------------------------------
from modules.conversation import chat, reinitialiser_session, get_stats_session
from core.router import router, Route
from core.memory import MemoryManager
from modules.calculs.poutre   import calculer_poutre
from modules.calculs.poteau   import calculer_poteau
from modules.calculs.semelle  import calculer_semelle
from modules.calculs.dalle    import calculer_dalle
from modules.calculs.chaine   import chainer_et_calculer
from modules.calculs.verifications import verifier_projet
from modules.rag.moteur    import repondre_avec_rag
from modules.rag.indexeur  import indexer_document, lister_documents, stats_collection
from modules.estimation    import estimer_projet
from modules.rapport.rapport_pdf import generer_rapport_projet
from utils.validateur import valider_poutre, valider_dalle, valider_poteau, valider_semelle
from utils.logger import log
from core.explications import (
    generer_explication_dalle, generer_explication_poutre,
    generer_explication_poteau, generer_explication_semelle,
)

# ---------------------------------------------------------------------------
# Chargement des types de projets
# ---------------------------------------------------------------------------
_DATA_DIR     = Path(__file__).resolve().parent / "data"
_PROJETS_PATH = _DATA_DIR / "projet_types.json"

def _charger_projets() -> dict:
    try:
        with open(_PROJETS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}

PROJETS = _charger_projets()

CAS_TYPES_PATH = _DATA_DIR / "cas_types.json"

def _charger_cas_types() -> dict:
    try:
        with open(CAS_TYPES_PATH, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"demo": [], "quick_demos": []}

CAS_TYPES = _charger_cas_types()

# ---------------------------------------------------------------------------
# État global de session
# ---------------------------------------------------------------------------
_dernier_projet:  dict | None = None
_derniere_source: str         = ""
_debug_mode:      bool        = False
_memory:          MemoryManager | None = None


# ---------------------------------------------------------------------------
# Extraction de paramètres depuis le texte
# ---------------------------------------------------------------------------
def extraire_parametres(message: str) -> dict:
    params: dict = {}
    for nom in ["L", "Lx", "Ly", "b", "h", "q", "Nu", "a", "q_sol", "g"]:
        m = re.search(rf"\b{nom}\s*=\s*([\d.]+)", message, re.IGNORECASE)
        if m:
            params[nom] = float(m.group(1))
    for beton in ["C20/25", "C25/30", "C30/37", "C35/45", "C40/50", "C45/55", "C50/60"]:
        if beton in message:
            params["beton"] = beton
            break
    return params


# ---------------------------------------------------------------------------
# Affichage d'un résultat de calcul
# ---------------------------------------------------------------------------
def afficher_resultat(r: dict, type_calcul: str) -> None:
    global _derniere_source
    _derniere_source = f"Module Vérité — {r.get('version','N/A')}"
    verdict = r.get("verdict", "N/A")
    ic = "✅" if "CONFORME" in verdict and "NON" not in verdict else "⚠️ " if "PROCHE" in verdict else "❌"

    print(f"\n{'═'*52}")
    print(f"  CALCUL {type_calcul.upper()}")
    print(f"{'═'*52}")

    verifs = r.get("verifications", {})
    if verifs:
        print("  Vérifications EC2 :")
        for nom, contenu in verifs.items():
            if not isinstance(contenu, dict):
                continue
            if nom == "ELS_fleche":
                for sous in ("statut_L250", "statut_L500"):
                    st = contenu.get(sous, "N/A")
                    i2 = "✅" if st=="VERT" else "⚠️ " if st=="ORANGE" else "❌"
                    print(f"    {i2} Flèche {'L/250' if '250' in sous else 'L/500'}")
                continue
            st = contenu.get("statut", "N/A")
            i2 = "✅" if st=="VERT" else "⚠️ " if st=="ORANGE" else "❌"
            print(f"    {i2} {nom.replace('_',' ')}")

    print(f"\n  {ic} Verdict : {verdict}")
    print(f"{'─'*52}")
    print("  ⚠️  Validation par un ingénieur qualifié requise.\n")


# ---------------------------------------------------------------------------
# Traitement d'un calcul depuis le message
# ---------------------------------------------------------------------------
def traiter_calcul(user_input: str) -> bool:
    params = extraire_parametres(user_input)
    beton  = params.get("beton", "C25/30")
    msg    = user_input.lower()

    if "poteau" in msg and params.get("Nu") and params.get("b") and params.get("h"):
        rv = valider_poteau(params["Nu"], params["b"], params["h"])
        if not rv.valide:
            print("IONA ❌ Paramètres invalides :\n" + "\n".join(f"  • {e}" for e in rv.erreurs))
            return True
        r = calculer_poteau(params["Nu"], params["b"], params["h"], beton)
        afficher_resultat(r, "poteau BA")
        log("calcul", user_input, output=r.get("verdict",""))
        return True

    if "semelle" in msg and params.get("Nu"):
        a     = params.get("a", 300)
        q_sol = params.get("q_sol", 200)
        rv    = valider_semelle(params["Nu"], q_sol, a)
        if not rv.valide:
            print("IONA ❌ Paramètres invalides :\n" + "\n".join(f"  • {e}" for e in rv.erreurs))
            return True
        r = calculer_semelle(params["Nu"], q_sol, a, beton=beton)
        afficher_resultat(r, "semelle")
        log("calcul", user_input, output=r.get("verdict",""))
        return True

    if "dalle" in msg and params.get("Lx") and params.get("Ly") and params.get("q"):
        rv = valider_dalle(params["Lx"], params["Ly"], params["q"])
        if not rv.valide:
            print("IONA ❌ Paramètres invalides :\n" + "\n".join(f"  • {e}" for e in rv.erreurs))
            return True
        r = calculer_dalle(params["Lx"], params["Ly"], params["q"],
                           g=params.get("g",0), beton=beton,
                           Lx_unite="mm", Ly_unite="mm",
                           q_unite="kN/m²", g_unite="kN/m²")
        afficher_resultat(r, "dalle")
        log("calcul", user_input, output=r.get("verdict",""))
        return True

    if params.get("L") and params.get("b") and params.get("q"):
        h_est = params.get("h", params["L"] / 10)
        rv    = valider_poutre(params["b"], h_est, params["L"], 25, params["q"])
        if not rv.valide:
            print("IONA ❌ Paramètres invalides :\n" + "\n".join(f"  • {e}" for e in rv.erreurs))
            return True
        if rv.warnings:
            print("IONA ⚠️  Avertissements :")
            for w in rv.warnings:
                print(f"  • {w}")
        r = calculer_poutre(params["L"], params["b"], params["q"],
                            g=params.get("g",0), beton=beton,
                            L_unite="mm", b_unite="mm",
                            q_unite="kN/m", g_unite="kN/m")
        afficher_resultat(r, "poutre BA")
        log("calcul", user_input, output=r.get("verdict",""))
        return True

    return False


# ---------------------------------------------------------------------------
# Aide
# ---------------------------------------------------------------------------
def afficher_aide() -> None:
    print("""
IONA — Commandes disponibles
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Calculs directs :
  Poutre  : L=5000 b=250 q=15 [C25/30] [g=5]
  Poteau  : Nu=800 b=300 h=300 [C25/30]
  Semelle : Nu=800 a=300 q_sol=200
  Dalle   : Lx=4000 Ly=5000 q=2.5 [C25/30]

Projets complets :
  !projet              → liste des projets disponibles
  !projet R1_bureau    → chaînage complet + vérifications
  !detail dalle | poutre | poteau | semelle
  !verif               → rapport vérificateur seul
  !rapport             → générer la note de calcul PDF
  !estime [variante]   → estimation FCFA (economique|standard|premium)

RAG documentaire :
  !index chemin.pdf    → indexer un document
  !liste               → documents indexés
  !stats               → statistiques base RAG

Session :
  !sauve [nom]  !charge [nom]  !reset  !session
  !debut / !fin  !fichier chemin.txt
  !source  !debug  !aide  !fin
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
""")


# ---------------------------------------------------------------------------
# Boucle principale
# ---------------------------------------------------------------------------
def main() -> None:
    global _dernier_projet, _derniere_source, _debug_mode, _memory

    _memory = MemoryManager(llm_call=chat)

    print("═" * 54)
    print("  IONA — Assistant IA Génie Civil")
    print("  Projet Compagnon — Bénin")
    print("═" * 54)
    print("  Tapez !aide pour la liste des commandes\n")

    mode_multiligne:   bool      = False
    lignes_multiligne: list[str] = []

    while True:
        try:
            user_input = input("... " if mode_multiligne else "Vous : ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nIONA : À bientôt.")
            break

        if not user_input:
            continue

        # ── Mode multi-lignes ──────────────────────────────────────────────
        if mode_multiligne:
            if user_input == "!fin":
                mode_multiligne = False
                texte = " ".join(lignes_multiligne)
                lignes_multiligne = []
                for ligne in [l.strip() for l in texte.replace(";","\n").split("\n") if l.strip()]:
                    print(f"\n─── {ligne[:60]} ───")
                    d = router(ligne)
                    if d.route == Route.CALCUL:
                        if not traiter_calcul(ligne):
                            print("IONA : Paramètres incomplets.")
                    else:
                        reply = chat(ligne)
                        _memory.ajouter_tour("user", ligne)
                        _memory.ajouter_tour("assistant", reply)
                        print(f"IONA : {reply}")
            else:
                lignes_multiligne.append(user_input)
            continue

        # ── Commandes ─────────────────────────────────────────────────────

        if user_input == "!fin":
            print("IONA : À bientôt.")
            break

        if user_input == "!aide":
            afficher_aide()
            continue

        if user_input == "!debut":
            mode_multiligne, lignes_multiligne = True, []
            print("IONA : Mode multi-lignes. Tapez !fin pour terminer.")
            continue

        if user_input == "!debug":
            _debug_mode = not _debug_mode
            print(f"IONA : Debug {'activé' if _debug_mode else 'désactivé'}.")
            continue

        if user_input == "!reset":
            reinitialiser_session()
            _memory.reinitialiser_session()
            _dernier_projet = None
            print("IONA : Session réinitialisée.")
            continue

        if user_input == "!session":
            s = get_stats_session()
            m = _memory.get_stats()
            print(f"IONA : {s['tours']} tours | modèle : {s['modele']} | "
                  f"résumé {m['longueur_resume_chars']} chars | {m['nb_faits_extraits']} faits")
            continue

        if user_input == "!source":
            print(f"IONA : {_derniere_source or 'Aucune source.'}")
            continue

        if user_input.startswith("!index"):
            chemin = user_input.replace("!index","").strip()
            if not chemin:
                print("IONA : Usage : !index chemin/fichier.pdf")
                continue
            r = indexer_document(chemin)
            print(f"IONA {'✅' if r.get('succes') else '❌'} {r.get('message') or r.get('erreur','?')}")
            continue

        if user_input == "!liste":
            docs = lister_documents()
            if not docs:
                print("IONA : Base vide. Utilisez !index pour indexer des documents.")
            else:
                for d in docs:
                    print(f"  • {d['source']} ({d['nb_chunks']} chunks)")
            continue

        if user_input == "!stats":
            s = stats_collection()
            print(f"IONA : {s['nb_chunks_total']} chunks | {s['nb_documents']} documents")
            continue

        if user_input.startswith("!projet"):
            nom = user_input.replace("!projet","").strip()
            if not nom:
                print("IONA : Projets disponibles :")
                for cle, p in PROJETS.items():
                    print(f"  • {cle} : {p['nom']}")
                continue
            if nom not in PROJETS:
                print(f"IONA : '{nom}' non trouvé. Tapez !projet pour la liste.")
                continue
            print(f"IONA : Calcul de '{PROJETS[nom]['nom']}'...")
            resultat = chainer_et_calculer(PROJETS[nom])
            if "erreur" in resultat:
                print(f"IONA ❌ {resultat['erreur']}")
                continue
            _dernier_projet = resultat
            rs = resultat.get("rapport_synthese", {})
            c  = resultat["calculs"]

            def _g(*keys): return str(_v(c, *keys))
            def _v(d, *keys, df="?"):
                for k in keys:
                    if not isinstance(d, dict): return df
                    d = d.get(k, df)
                return d

            print(f"""
╔══════════════════════════════════════════════╗
║  {resultat['projet']} — {resultat['etages']} étage(s)
╠══════════════════════════════════════════════╣
║  Dalle   h={_v(c,'dalle','h_mm')}mm  {_v(c,'dalle','choix_treillis')}
╠══════════════════════════════════════════════╣
║  Poutre  {_v(c,'poutre','geometrie','b')}×{_v(c,'poutre','geometrie','h_estimee')}mm
║          {_v(c,'poutre','armatures_longitudinales','choix','notation')}
║          {_v(c,'poutre','verdict')}
╠══════════════════════════════════════════════╣
║  Poteau  {_v(c,'poteau','geometrie','b_mm')}×{_v(c,'poteau','geometrie','h_mm')}mm
║          {_v(c,'poteau','armatures_longitudinales','choix','notation')}
║          {_v(c,'poteau','verdict')}
╠══════════════════════════════════════════════╣
║  Semelle {_v(c,'semelle','cote_semelle_mm')}×{_v(c,'semelle','cote_semelle_mm')}mm
║          h={_v(c,'semelle','hauteur_mm')}mm | {_v(c,'semelle','verdict')}
╠══════════════════════════════════════════════╣
║  Verdict global : {rs.get('verdict_global','N/A')}
╚══════════════════════════════════════════════╝
⚠️  Validation par un ingénieur qualifié requise.
""")
            verif = verifier_projet(resultat)
            emo   = {"ÉLEVÉE":"🟢","BONNE":"🟡","MOYENNE":"🟠","FAIBLE":"🔴"}
            print(f"  Confiance : {emo.get(verif['confiance'],'?')} {verif['confiance']}")
            for a in verif["alertes"]:
                niv = a.get("niveau","")
                ic  = "❌" if niv=="CRITIQUE" else "⚠️ " if niv=="ATTENTION" else "ℹ️ "
                print(f"  {ic} [{niv}] {a.get('element','')} — {a.get('message','')}")
                if a.get("recommandation"):
                    print(f"     → {a['recommandation']}")
            continue

        

        if user_input.startswith("!detail"):
            element = user_input.replace("!detail","").strip().lower()
            if not _dernier_projet:
                print("IONA : Lancez d'abord !projet.")
                continue
            c = _dernier_projet["calculs"]
            if   "dalle"   in element: print(generer_explication_dalle(c["dalle"]))
            elif "poutre"  in element: print(generer_explication_poutre(c["poutre"]))
            elif "poteau"  in element: print(generer_explication_poteau(c["poteau"]))
            elif "semelle" in element: print(generer_explication_semelle(c["semelle"]))
            else: print("IONA : !detail dalle | poutre | poteau | semelle")
            continue

        if user_input == "!verif":
            if not _dernier_projet:
                print("IONA : Lancez d'abord !projet.")
                continue
            verif = verifier_projet(_dernier_projet)
            print(f"\n  Confiance : {verif['confiance']} (score={verif['score']})")
            for a in verif["alertes"]:
                niv = a.get("niveau","")
                ic  = "❌" if niv=="CRITIQUE" else "⚠️ " if niv=="ATTENTION" else "ℹ️ "
                print(f"  {ic} {a.get('message','')}")
                if a.get("recommandation"):
                    print(f"     → {a['recommandation']}")
            continue

        if user_input.startswith("!rapport"):
             if not _dernier_projet:
                print("IONA : Lancez d'abord !projet.")
                continue
             from modules.export import lancer_export
             verif = verifier_projet(_dernier_projet)
             est   = estimer_projet(_dernier_projet) if _dernier_projet else None
             lancer_export(_dernier_projet, verification=verif, estimation=est)
             continue

        if user_input.startswith("!estime"):
            if not _dernier_projet:
                print("IONA : Lancez d'abord !projet.")
                continue
            variante = "standard"
            for v in ("economique","premium"):
                if v in user_input.lower():
                    variante = v
                    break
            est = estimer_projet(_dernier_projet, variante=variante)
            e   = est.couts
            q   = est.quantitatif
            dev = e.get("devise","FCFA")
            print(f"""
╔══════════════════════════════════════════════╗
║  ESTIMATION ({variante.upper()}) — {dev}
╠══════════════════════════════════════════════╣
║  Béton    {e['beton']['cout']:>18,.0f} {dev}
║  Acier    {e['acier']['cout']:>18,.0f} {dev}
║  Coffrage {e['coffrage']['cout']:>18,.0f} {dev}
╠══════════════════════════════════════════════╣
║  Matériaux    {e['sous_total_materiaux']:>14,.0f} {dev}
║  Main d'œuvre {e['main_oeuvre']:>14,.0f} {dev}
║  Transport    {e['transport']:>14,.0f} {dev}
║  Divers       {e['divers']:>14,.0f} {dev}
╠══════════════════════════════════════════════╣
║  Total HT  {e['total_ht']:>16,.0f} {dev}
║  TVA 18%   {e['tva']:>16,.0f} {dev}
║  TOTAL TTC {e['total_ttc']:>16,.0f} {dev}
╚══════════════════════════════════════════════╝
""")
            for a in est.alertes:
                print(f"  ⚠️  {a}")
            continue

        if user_input.startswith("!sauve"):
            if not _dernier_projet:
                print("IONA : Aucun projet à sauvegarder.")
                continue
            nom    = user_input.replace("!sauve","").strip() or _dernier_projet["projet"].replace(" ","_")
            chemin = _DATA_DIR / f"{nom}.json"
            chemin.parent.mkdir(parents=True, exist_ok=True)
            with open(chemin, "w", encoding="utf-8") as f:
                json.dump(_dernier_projet, f, indent=2, ensure_ascii=False, default=str)
            print(f"IONA ✅ Sauvegardé : {chemin}")
            continue

        if user_input.startswith("!charge"):
            nom    = user_input.replace("!charge","").strip()
            chemin = _DATA_DIR / f"{nom}.json"
            if not chemin.exists():
                print(f"IONA : '{nom}' non trouvé.")
                continue
            with open(chemin, encoding="utf-8") as f:
                _dernier_projet = json.load(f)
            print(f"IONA ✅ Projet '{nom}' chargé.")
            continue

        if user_input.startswith("!fichier"):
            chemin = user_input.replace("!fichier","").strip()
            try:
                with open(chemin, encoding="utf-8") as f:
                    contenu = f.read()
            except FileNotFoundError:
                print(f"IONA : Fichier '{chemin}' introuvable.")
                continue
            for ligne in [l.strip().replace(";", " ") for l in contenu.split("\n") if l.strip()]:
                print(f"\n─── {ligne[:60]} ───")
                d = router(ligne)
                if d.route == Route.CALCUL:
                    if not traiter_calcul(ligne):
                        print("IONA : Paramètres incomplets.")
                else:
                    reply = chat(ligne)
                    print(f"IONA : {reply}")
            continue

        if user_input.lower().startswith("quick "):
            from modules.quick_check import quick_check
            r = quick_check(user_input)
            if r and "type" in r:
                # Résultat simple (poutre, poteau, dalle, semelle)
                print(f"""
╔══════════════════════════════════════╗
║  QUICK CHECK — {r['type'].upper()}
╠══════════════════════════════════════╣
║ {'Portée' if 'portee' in r else 'Charge'} : {r.get('portee', r.get('charge', 'N/A'))}
║ Section     : {r.get('section_estimee', r.get('epaisseur_estimee', 'N/A'))}
║ Ferraillage : {r.get('ferraillage', r.get('treillis_x', 'N/A'))}
║ Verdict     : {r['verdict']}
╚══════════════════════════════════════╝
""")
            elif r and "dalle" in r:
                # Résultat quick_all — déjà affiché par la fonction
                pass
            else:
                print("IONA : Syntaxe : quick poutre 5m | quick poteau 800kN | quick dalle 4m | quick semelle 500kN | quick all 5m")
            continue

        if user_input.startswith("!demo"):
            arg = user_input.replace("!demo", "").strip()

            if not arg:
                print("\n╔══════════════════════════════════════════════╗")
                print("║         IONA — DÉMONSTRATIONS                ║")
                print("╠══════════════════════════════════════════════╣")
                print("║  Projets complets :                          ║")
                for d in CAS_TYPES.get("demo", []):
                    print(f"║  [{d['id']}] {d['nom']:<38}║")
                    print(f"║      → {d['commande']:<40}║")
                print("╠══════════════════════════════════════════════╣")
                print("║  Quick checks :                              ║")
                for d in CAS_TYPES.get("quick_demos", []):
                    print(f"║  [{d['id']}] {d['nom']:<38}║")
                    print(f"║      → {d['commande']:<40}║")
                print("╠══════════════════════════════════════════════╣")
                print("║  Tapez !demo [id]  ex: !demo q1             ║")
                print("╚══════════════════════════════════════════════╝\n")
            else:
                toutes = CAS_TYPES.get("demo", []) + CAS_TYPES.get("quick_demos", [])
                trouvee = next((d for d in toutes if d["id"] == arg), None)
                if not trouvee:
                    print(f"IONA : Démo '{arg}' non trouvée. Tapez !demo pour la liste.")
                else:
                    print(f"IONA : Lancement de '{trouvee['nom']}'...")
                    commande = trouvee["commande"]
                    if commande.startswith("quick "):
                        from modules.quick_check import quick_check
                        quick_check(commande)
                    else:
                        # Commande !projet — réinjecter dans la boucle
                        user_input = commande
                        nom = commande.replace("!projet", "").strip()
                        if nom in PROJETS:
                            print(f"IONA : Calcul de '{PROJETS[nom]['nom']}'...")
                            resultat = chainer_et_calculer(PROJETS[nom])
                            if "erreur" not in resultat:
                                _dernier_projet = resultat
                                print(f"IONA : Projet calculé. Tapez !rapport ou !detail.")
            continue

        if user_input == "!web":
            from modules.web.serveur import lancer_serveur
            import threading
            threading.Thread(
                target=lancer_serveur,
                kwargs={"ouvrir_navigateur": True},
                daemon=True
            ).start()
            print("IONA ✅ Interface web lancée → http://localhost:8080")
            continue

        # Séparateur ;
        if ";" in user_input:
            texte = user_input.replace(";", " ")
            d     = router(texte)
            if d.route == Route.CALCUL:
                if not traiter_calcul(texte):
                    print("IONA : Paramètres incomplets.")
            else:
                reply = chat(texte)
                _memory.ajouter_tour("user", texte)
                _memory.ajouter_tour("assistant", reply)
                print(f"IONA : {reply}")
            continue

        # ── Routage principal ─────────────────────────────────────────────
        decision = router(user_input)
        if _debug_mode:
            print(f"  [DEBUG] route={decision.route.value} méthode={decision.methode}")

        if decision.route == Route.RAG:
            t0  = time.time()
            res = repondre_avec_rag(user_input)
            if res["nb_passages"] > 0:
                _derniere_source = f"RAG — {res['sources'][0] if res['sources'] else '?'}"
                print(f"\nIONA [✅ Documentaire | {res['confiance_rag']}] :\n{res['reponse']}\n")
            else:
                print("IONA [❌ Aucun doc pertinent] : Indexez les normes avec !index\n")
            if _debug_mode:
                print(f"  [DEBUG] {round(time.time()-t0,2)}s | {res['nb_passages']} passages")
            log("main_rag", user_input, output=f"confiance={res['confiance_rag']}")

        elif decision.route == Route.CALCUL:
            if not traiter_calcul(user_input):
                print("IONA [❌ Incomplet] : Vérifiez la syntaxe. Tapez !aide.")
            log("main_calcul", user_input)

        else:
            _derniere_source = "LLM — sans source vérifiée"
            contexte = _memory.contexte_pour_llm()
            prompt   = f"{contexte}\n\nQuestion : {user_input}" if contexte else user_input
            reply    = chat(prompt)
            _memory.ajouter_tour("user", user_input)
            _memory.ajouter_tour("assistant", reply)
            print(f"\nIONA [⚠️  Estimation] : {reply}\n")
            log("main_conv", user_input, output=reply[:100])


# ---------------------------------------------------------------------------
if __name__ == "__main__":
    main()