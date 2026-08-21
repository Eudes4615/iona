from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from modules.calculs.dalle import calculer_dalle
from modules.calculs.poteau import calculer_poteau
from modules.calculs.poutre import calculer_poutre
from modules.calculs.semelle import calculer_semelle
from utils.validateur import valider_poutre
from utils import logger


def main() -> None:
    poutre = calculer_poutre(L=6000, b=300, q=40, beton="C25/30")
    assert "erreur" not in poutre
    assert poutre["armatures_longitudinales"]["As_mm2"] > 0

    poteau = calculer_poteau(Nu=500, b=300, h=300, beton="C25/30")
    assert "erreur" not in poteau
    assert poteau["As_mm2"] >= 0

    dalle = calculer_dalle(Lx=4000, Ly=5000, q=6, beton="C25/30")
    assert dalle["Mx_kN_m"] > 0 and dalle["My_kN_m"] > 0

    semelle = calculer_semelle(Nu=500, q_sol=200, a=300, beton="C25/30")
    assert "erreur" not in semelle
    assert semelle["S_necessaire_m2"] > 0

    validation = valider_poutre(b=300, h=500, L=6000, fck=25, q=40)
    assert len(getattr(validation, "erreurs", [])) == 0

    logger.log("ci", "smoke", output="pass")
    logger.flush_logs()
    logger.shutdown_logs()
    print("iona smoke tests: PASS")


if __name__ == "__main__":
    main()
