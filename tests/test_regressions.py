"""Régressions ciblées pour les intégrations et le noyau de calcul d'IONA."""

from __future__ import annotations

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modules.calculs.chaine import _valider_projet
from modules.calculs.dalle import calculer_dalle

try:
    from core.router import Route, router
except Exception:  # dépendance Ollama optionnelle dans l'environnement de test
    Route = None
    router = None

try:
    from modules import conversation
except Exception:
    conversation = None


class TestCalculs(unittest.TestCase):
    def test_charge_permanente_respecte_son_unite(self):
        en_kn = calculer_dalle(
            Lx=4000, Ly=5000, q=6, g=2,
            q_unite="kN/m²", g_unite="kN/m²",
        )
        en_n = calculer_dalle(
            Lx=4000, Ly=5000, q=6, g=2000,
            q_unite="kN/m²", g_unite="N/m²",
        )
        self.assertAlmostEqual(
            en_kn["charges"]["G_kNm2"],
            en_n["charges"]["G_kNm2"],
            places=3,
        )
        self.assertAlmostEqual(en_kn["q_elu_kN_m2"], en_n["q_elu_kN_m2"], places=3)

    def test_projet_refuse_une_geometrie_nulle(self):
        projet = {
            "nom": "R+1 Test",
            "beton": "C25/30",
            "epaisseur_dalle": 150,
            "portee_dalle": 0,
            "largeur_dalle": 5000,
            "charge_permanente": 1,
            "charge_exploitation": 2,
            "portee_poutre_max": 5000,
            "section_poutre_b": 250,
            "section_poteau_b": 300,
            "section_poteau_h": 300,
            "contrainte_sol": 150,
            "etages": 2,
        }
        erreurs = _valider_projet(projet)
        self.assertTrue(any("portee_dalle" in erreur for erreur in erreurs))

    def test_projet_refuse_un_nombre_detages_invalide(self):
        projet = {
            "nom": "R+1 Test",
            "beton": "C25/30",
            "epaisseur_dalle": 150,
            "portee_dalle": 4000,
            "largeur_dalle": 5000,
            "charge_permanente": 1,
            "charge_exploitation": 2,
            "portee_poutre_max": 5000,
            "section_poutre_b": 250,
            "section_poteau_b": 300,
            "section_poteau_h": 300,
            "contrainte_sol": 150,
            "etages": 0,
        }
        erreurs = _valider_projet(projet)
        self.assertTrue(any("etages" in erreur for erreur in erreurs))


@unittest.skipIf(router is None, "dépendances conversationnelles absentes")
class TestRoutage(unittest.TestCase):
    def test_commandes_explicites_ne_declenchent_pas_le_llm(self):
        with patch("core.router._arbitrage_llm") as arbitrage:
            self.assertEqual(router("!calcul vérifier une poutre").route, Route.CALCUL)
            self.assertEqual(router("!rag définir l'enrobage").route, Route.RAG)
            arbitrage.assert_not_called()


@unittest.skipIf(conversation is None, "client Ollama absent")
class TestConversation(unittest.TestCase):
    def setUp(self):
        conversation._modele_actif = None

    def test_selectionne_un_modele_tagge(self):
        reponse = SimpleNamespace(
            models=[SimpleNamespace(model="mistral:latest")]
        )
        with patch.object(conversation.ollama, "list", return_value=reponse):
            self.assertEqual(
                conversation._detecter_modele_disponible(),
                "mistral:latest",
            )


if __name__ == "__main__":
    unittest.main()
