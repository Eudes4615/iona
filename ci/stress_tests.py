from __future__ import annotations

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from modules.calculs.dalle import calculer_dalle
from modules.calculs.poteau import calculer_poteau
from modules.calculs.poutre import calculer_poutre
from modules.calculs.semelle import calculer_semelle
from utils import logger


def run_case(case_id: int) -> None:
    concrete = ("C20/25", "C25/30", "C30/37", "C35/45")[case_id % 4]
    poutre = calculer_poutre(L=4200 + case_id % 1800, b=250 + case_id % 180, q=20 + case_id % 20, beton=concrete)
    poteau = calculer_poteau(Nu=300 + case_id % 500, b=300 + case_id % 120, h=300 + case_id % 120, beton=concrete)
    dalle = calculer_dalle(Lx=3200 + case_id % 1800, Ly=3600 + case_id % 2200, q=3 + case_id % 5, beton=concrete)
    semelle = calculer_semelle(Nu=300 + case_id % 500, q_sol=150 + case_id % 120, a=250 + case_id % 160, beton=concrete)
    assert "erreur" not in poutre and poutre["armatures_longitudinales"]["As_mm2"] > 0
    assert "erreur" not in poteau and poteau["As_mm2"] >= 0
    assert dalle["Mx_kN_m"] > 0 and dalle["My_kN_m"] > 0
    assert "erreur" not in semelle and semelle["S_necessaire_m2"] > 0


def main() -> None:
    iterations = int(os.environ.get("STRESS_ITERATIONS", "100"))
    workers = int(os.environ.get("STRESS_WORKERS", "4"))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(run_case, range(iterations)))
    logger.flush_logs()
    logger.shutdown_logs()
    print(f"iona stress tests: PASS ({iterations} cases, {workers} workers)")


if __name__ == "__main__":
    main()
