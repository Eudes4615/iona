"""
10 cas de reference pour le Module Verite.
A lancer apres chaque modification des calculs.
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from modules.calculs.poutre import calculer_poutre
from modules.calculs.poteau import calculer_poteau
from modules.calculs.semelle import calculer_semelle
from modules.calculs.dalle import calculer_dalle
from utils.validateur import valider_poutre

TESTS_OK = 0
TESTS_KO = 0

def test(nom, condition):
    global TESTS_OK, TESTS_KO
    if condition:
        print(f"  [OK] {nom}")
        TESTS_OK += 1
    else:
        print(f"  [KO] {nom}")
        TESTS_KO += 1

print("=" * 50)
print("TESTS MODULE VERITE")
print("=" * 50)

# 1. Poutre standard
print("\n1. Poutre standard")
r = calculer_poutre(L=6000, b=300, q=50, beton="C25/30")
test("Verdict calculé", r["verdict"] in {"CONFORME", "CONFORME — PROCHE DES LIMITES", "NON CONFORME"})
test("As > 0", r["armatures_longitudinales"]["As_requis_mm2"] > 0)
test("Choix barres non vide", len(r["armatures_longitudinales"]["choix"]["notation"]) > 0)

# 2. Poutre avec autre beton
print("\n2. Poutre C30/37")
r = calculer_poutre(L=5000, b=250, q=40, beton="C30/37")
test("Verdict calculé", r["verdict"] in {"CONFORME", "CONFORME — PROCHE DES LIMITES", "NON CONFORME"})
test("fck = 30", r["materiaux"]["fck"] == 30)

# 3. Beton inconnu
print("\n3. Beton inconnu")
r = calculer_poutre(L=6000, b=300, q=50, beton="C90/105")
test("Erreur detectee", "erreur" in r)

# 4. Poteau beton seul suffisant
print("\n4. Poteau - beton seul")
r = calculer_poteau(Nu=500, b=300, h=300, beton="C25/30")
test("Beton suffisant", r["verdict"].startswith("CONFORME"))

# 5. Poteau avec aciers
print("\n5. Poteau - aciers necessaires")
r = calculer_poteau(Nu=2000, b=300, h=300, beton="C20/25")
test("Aciers calcules", r["As_mm2"] > 200)

# 6. Semelle standard
print("\n6. Semelle standard")
r = calculer_semelle(Nu=500, q_sol=200, a=300)
test("Surface > 0", r["S_necessaire_m2"] > 0)
test("Hauteur > 0", r["hauteur_mm"] > 0)

# 7. Semelle sol faible
print("\n7. Semelle sol faible")
r = calculer_semelle(Nu=800, q_sol=100, a=300)
test("Surface plus grande", r["S_necessaire_m2"] > 4)

# 8. Dalle standard
print("\n8. Dalle standard")
r = calculer_dalle(Lx=4000, Ly=5000, q=6, beton="C25/30")
test("Epaisseur >= 120mm", r["h_mm"] >= 120)
test("Treillis defini", "ST" in r["choix_treillis"])

# 9. Dalle avec autre rapport
print("\n9. Dalle 6x4m")
r = calculer_dalle(Lx=6000, Ly=4000, q=8, beton="C30/37")
test("Mx > 0", r["Mx_kN_m"] > 0)
test("My > 0", r["My_kN_m"] > 0)

# 10. Validation entrees
print("\n10. Validation entrees")
validation = valider_poutre(b=-300, h=500, L=6000, fck=200, q=50)
test("Detecte b negatif", len(validation.erreurs) > 0)
test("Detecte fck excessif", any("fck" in e.lower() for e in validation.erreurs))

# Resume
print("\n" + "=" * 50)
print(f"RESULTAT : {TESTS_OK} OK / {TESTS_KO} KO / {TESTS_OK + TESTS_KO} total")
if TESTS_KO == 0:
    print("Tous les tests reussis !")
else:
    print(f"ATTENTION : {TESTS_KO} echecs !")
print("=" * 50)
if TESTS_KO:
    raise SystemExit(1)
