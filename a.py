from modules.calculs.chaine import chainer_et_calculer
import json
projet = {"nom":"R+1","beton":"C25/30","epaisseur_dalle":150,
    "portee_dalle":4000,"largeur_dalle":5000,"charge_permanente":5.0,
    "charge_exploitation":2.5,"portee_poutre_max":5000,"section_poutre_b":250,
    "section_poteau_b":250,"section_poteau_h":250,"contrainte_sol":150,
    "nb_poutres":2,"hauteur_etage_mm":3000}
r = chainer_et_calculer(projet)
print(json.dumps(r["calculs"]["poutre"], indent=2, default=str))