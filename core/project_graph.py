"""
iona/core/project_graph.py — IONA IUEP
=======================================
Digital Twin sémantique basé sur NetworkX.

Responsabilités :
  1. Construction du graphe à partir d'un IonaProject
  2. Requêtes topologiques (chemins de charge, voisins)
  3. Détection de collisions géométriques via Shapely
  4. Analyse critique par LLM (rôle : bureau de contrôle)
  5. Export JSON pour visualisation

Architecture (Séparation des responsabilités) :
  ┌─────────────────┐    ┌──────────────────┐    ┌──────────────────┐
  │  IonaProject    │───▶│  ProjectGraph    │───▶│  GraphAnalyzer   │
  │  (données)      │    │  (topologie)     │    │  (critique IA)   │
  └─────────────────┘    └──────────────────┘    └──────────────────┘

Dépendances :
  pip install networkx shapely

Dépendance optionnelle :
  pip install matplotlib   # pour la visualisation
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Generator, List, Optional, Set, Tuple
from uuid import UUID

logger = logging.getLogger("iona.graph")

try:
    import networkx as nx
    NX_AVAILABLE = True
except ImportError:
    NX_AVAILABLE = False
    logger.error("NetworkX requis : pip install networkx")

try:
    from shapely.geometry import Polygon, MultiPolygon
    from shapely.ops import unary_union
    SHAPELY_AVAILABLE = True
except ImportError:
    SHAPELY_AVAILABLE = False
    logger.warning("Shapely non disponible — détection collision désactivée")

from iona.core.models import (
    IonaProject, IonaElement, IonaEdge,
    EdgeType, ConfidenceLevel,
    ElementType,
)


# ===========================================================================
# RÉSULTATS STRUCTURÉS
# ===========================================================================

@dataclass
class CollisionReport:
    """Résultat d'une détection de collision entre deux éléments."""
    element_a_id:   str
    element_a_name: str
    element_a_type: str
    element_b_id:   str
    element_b_name: str
    element_b_type: str
    overlap_area_m2: float
    severity:       str   # "CRITIQUE" | "ATTENTION" | "INFO"
    message:        str


@dataclass
class LoadPathReport:
    """Chemin de charge depuis un élément jusqu'au sol."""
    origin_id:   str
    origin_name: str
    path_nodes:  List[str] = field(default_factory=list)
    path_labels: List[str] = field(default_factory=list)
    total_load_kn: float   = 0.0
    is_complete:   bool    = False   # True si atteint une semelle


@dataclass
class GraphAnalysis:
    """Rapport complet de l'analyse du graphe."""
    project_name:       str
    nb_nodes:           int
    nb_edges:           int
    mean_confidence:    float
    disconnected_nodes: List[str]
    collisions:         List[CollisionReport]
    load_paths:         List[LoadPathReport]
    orphan_columns:     List[str]
    orphan_beams:       List[str]
    ai_critique:        Optional[str] = None


# ===========================================================================
# GRAPHE PRINCIPAL
# ===========================================================================

class ProjectGraph:
    """
    Construit et interroge le Digital Twin sémantique d'un projet IONA.

    Usage :
        loader = IfcLoader()
        result = loader.load("projet.ifc")
        graph  = ProjectGraph(result.project)
        report = graph.full_analysis()
    """

    def __init__(self, project: IonaProject):
        if not NX_AVAILABLE:
            raise ImportError("NetworkX requis : pip install networkx")
        self.project = project
        self.G: Any  = nx.DiGraph()   # Graphe orienté (StructuralSupport suit la gravité)
        self._id_to_element: Dict[str, IonaElement] = {}
        self._build()

    # ------------------------------------------------------------------
    # CONSTRUCTION DU GRAPHE
    # ------------------------------------------------------------------

    def _build(self) -> None:
        """
        Construit le graphe DiGraph à partir de l'IonaProject.

        Étapes :
          1. Ajout des nœuds (un par IonaElement)
          2. Ajout des arêtes (IonaEdge → nx edge avec attributs)
        """
        # ── Nœuds ────────────────────────────────────────────────────
        for elem in self.project.all_elements:
            node_id = str(elem.id)
            self._id_to_element[node_id] = elem
            self.G.add_node(node_id, **elem.to_node_attrs())

        # ── Arêtes ───────────────────────────────────────────────────
        for edge in self.project.edges:
            src = str(edge.source_id)
            tgt = str(edge.target_id)
            if src in self.G and tgt in self.G:
                self.G.add_edge(src, tgt, **edge.to_edge_attrs())
            else:
                logger.warning(
                    f"Arête ignorée : {src} → {tgt} (nœud absent du graphe)"
                )

        logger.info(
            f"[Graph] construit : "
            f"{self.G.number_of_nodes()} nœuds | "
            f"{self.G.number_of_edges()} arêtes"
        )

    # ------------------------------------------------------------------
    # REQUÊTES TOPOLOGIQUES
    # ------------------------------------------------------------------

    def get_element(self, node_id: str) -> Optional[IonaElement]:
        """Retourne l'IonaElement associé à un ID de nœud."""
        return self._id_to_element.get(node_id)

    def neighbors_of(self, node_id: str) -> List[IonaElement]:
        """Retourne les éléments directement connectés (successeurs)."""
        return [
            self._id_to_element[n]
            for n in self.G.successors(node_id)
            if n in self._id_to_element
        ]

    def predecessors_of(self, node_id: str) -> List[IonaElement]:
        """Retourne les éléments qui chargent l'élément donné."""
        return [
            self._id_to_element[n]
            for n in self.G.predecessors(node_id)
            if n in self._id_to_element
        ]

    def disconnected_nodes(self) -> List[str]:
        """Retourne les IDs des nœuds isolés (aucune arête)."""
        return [n for n in self.G.nodes() if self.G.degree(n) == 0]

    def load_path(self, origin_id: str) -> LoadPathReport:
        """
        Trace le chemin de charge depuis un élément jusqu'à une semelle.
        Utilise BFS/DFS sur les arêtes StructuralSupport + LoadPath.
        """
        elem = self._id_to_element.get(origin_id)
        report = LoadPathReport(
            origin_id   = origin_id,
            origin_name = elem.name if elem else "?",
        )

        relevant_edges = {
            (u, v)
            for u, v, d in self.G.edges(data=True)
            if d.get("type") in (
                EdgeType.STRUCTURAL_SUPPORT.value,
                EdgeType.LOAD_PATH.value,
            )
        }
        sub = nx.DiGraph()
        sub.add_edges_from(relevant_edges)

        if origin_id not in sub:
            report.path_nodes = [origin_id]
            return report

        # DFS vers les semelles
        for node in nx.dfs_preorder_nodes(sub, origin_id):
            report.path_nodes.append(node)
            elem_n = self._id_to_element.get(node)
            if elem_n:
                report.path_labels.append(f"{elem_n.element_type.value}:{elem_n.name}")
                if elem_n.axial_force_kn:
                    report.total_load_kn += elem_n.axial_force_kn
                if elem_n.element_type == ElementType.FOOTING:
                    report.is_complete = True
                    break

        return report

    def elements_by_type(self, elem_type: ElementType) -> List[IonaElement]:
        """Retourne tous les éléments d'un type donné."""
        return [
            e for e in self._id_to_element.values()
            if e.element_type == elem_type
        ]

    def edges_of_type(self, edge_type: EdgeType) -> List[Tuple[str, str, Dict]]:
        """Retourne toutes les arêtes d'un type donné."""
        return [
            (u, v, d)
            for u, v, d in self.G.edges(data=True)
            if d.get("type") == edge_type.value
        ]

    # ------------------------------------------------------------------
    # DÉTECTION DE COLLISIONS (Shapely)
    # ------------------------------------------------------------------

    def detect_collisions(self) -> List[CollisionReport]:
        """
        Détecte les chevauchements géométriques 2D entre éléments
        qui ne devraient pas se superposer (ex: deux colonnes, deux murs).
        """
        reports: List[CollisionReport] = []

        if not SHAPELY_AVAILABLE:
            logger.warning("Shapely absent — détection collision ignorée")
            return reports

        # Paires à vérifier (même type → collision probable si overlap)
        candidates: List[List[IonaElement]] = [
            self.project.columns,
            self.project.walls,
            self.project.beams,
        ]

        for group in candidates:
            n = len(group)
            for i in range(n):
                for j in range(i + 1, n):
                    a, b = group[i], group[j]
                    fp_a = a.footprint()
                    fp_b = b.footprint()
                    if fp_a is None or fp_b is None:
                        continue
                    if not fp_a.intersects(fp_b):
                        continue
                    intersection = fp_a.intersection(fp_b)
                    overlap_mm2  = intersection.area
                    overlap_m2   = overlap_mm2 / 1_000_000

                    if overlap_m2 < 0.001:
                        continue   # bruit géométrique

                    severity = (
                        "CRITIQUE"  if overlap_m2 > 0.10 else
                        "ATTENTION" if overlap_m2 > 0.01 else
                        "INFO"
                    )

                    reports.append(CollisionReport(
                        element_a_id   = str(a.id),
                        element_a_name = a.name,
                        element_a_type = a.element_type.value,
                        element_b_id   = str(b.id),
                        element_b_name = b.name,
                        element_b_type = b.element_type.value,
                        overlap_area_m2= round(overlap_m2, 4),
                        severity       = severity,
                        message        = (
                            f"Collision {a.element_type.value} '{a.name}' ↔ "
                            f"'{b.name}' — chevauchement {overlap_m2:.4f} m²"
                        ),
                    ))

        return reports

    # ------------------------------------------------------------------
    # ANALYSE COMPLÈTE
    # ------------------------------------------------------------------

    def full_analysis(
        self,
        llm_critique: bool = False,
        llm_fn: Optional[Any] = None,
    ) -> GraphAnalysis:
        """
        Produit un rapport complet du graphe.

        Args:
            llm_critique : si True et llm_fn fourni, demande une critique IA
            llm_fn       : callable(prompt: str) → str
        """
        # Éléments orphelins
        footing_ids = {str(f.id) for f in self.project.footings}
        beam_ids    = {str(b.id) for b in self.project.beams}

        structural_targets = {
            v for u, v, d in self.G.edges(data=True)
            if d.get("type") == EdgeType.STRUCTURAL_SUPPORT.value
        }
        load_path_targets = {
            v for u, v, d in self.G.edges(data=True)
            if d.get("type") == EdgeType.LOAD_PATH.value
        }

        orphan_cols = [
            str(c.id) for c in self.project.columns
            if str(c.id) not in {
                u for u, v, d in self.G.edges(data=True)
                if d.get("type") == EdgeType.STRUCTURAL_SUPPORT.value
            }
        ]
        orphan_beams = [
            str(b.id) for b in self.project.beams
            if str(b.id) not in structural_targets | load_path_targets
        ]

        # Chemins de charge des colonnes
        load_paths = [
            self.load_path(str(c.id))
            for c in self.project.columns
        ]

        # Collisions
        collisions = self.detect_collisions()

        # Critique IA
        ai_text: Optional[str] = None
        if llm_critique and llm_fn:
            ai_text = self._llm_critique(llm_fn)

        return GraphAnalysis(
            project_name       = self.project.name,
            nb_nodes           = self.G.number_of_nodes(),
            nb_edges           = self.G.number_of_edges(),
            mean_confidence    = self.project.mean_confidence,
            disconnected_nodes = self.disconnected_nodes(),
            collisions         = collisions,
            load_paths         = load_paths,
            orphan_columns     = orphan_cols,
            orphan_beams       = orphan_beams,
            ai_critique        = ai_text,
        )

    # ------------------------------------------------------------------
    # CRITIQUE IA (rôle : bureau de contrôle)
    # ------------------------------------------------------------------

    def _llm_critique(self, llm_fn: Any) -> Optional[str]:
        """
        Soumet un JSON du graphe au LLM pour critique technique.

        Le LLM joue le rôle d'un ingénieur en bureau de contrôle :
        il identifie les incohérences de conception, pas les calculs.
        """
        summary = self._to_critique_json()
        prompt = (
            "Tu es un ingénieur en bureau de contrôle technique.\n"
            "Tu reçois le modèle structurel JSON ci-dessous.\n"
            "Identifie uniquement les incohérences de conception :\n"
            "  - Conflits d'axes ou de niveaux\n"
            "  - Épaisseurs de dalles suspectes (< 100 mm ou > 400 mm)\n"
            "  - Discontinuité de la chaîne de charge (colonne sans semelle)\n"
            "  - Sections hors normes EC2 (poteaux < 200×200 mm)\n"
            "  - Matériaux incohérents (béton C20 pour R+3)\n\n"
            "Format de réponse :\n"
            "  [CRITIQUE] ... ou [ATTENTION] ... ou [OK] Aucune anomalie.\n\n"
            f"Modèle JSON :\n{summary}"
        )
        try:
            return llm_fn(prompt).strip()
        except Exception as exc:
            logger.warning(f"Critique IA échouée : {exc}")
            return None

    def _to_critique_json(self) -> str:
        """Sérialise le graphe en JSON compact pour la critique IA."""
        nodes_sample = []
        for node_id, attrs in list(self.G.nodes(data=True))[:50]:  # max 50 nœuds
            nodes_sample.append({
                "id":       node_id[:8],
                "type":     attrs.get("type"),
                "name":     attrs.get("name"),
                "material": attrs.get("grade"),
                "w_mm":     attrs.get("width_mm"),
                "h_mm":     attrs.get("height_mm"),
                "t_mm":     attrs.get("thickness_mm"),
                "fck_mpa":  attrs.get("fck_mpa"),
                "conf":     attrs.get("confidence"),
                "flags":    attrs.get("flags"),
            })
        edges_sample = [
            {
                "src":  u[:8],
                "tgt":  v[:8],
                "type": d.get("type"),
                "load": d.get("weight"),
            }
            for u, v, d in list(self.G.edges(data=True))[:30]
        ]
        return json.dumps({
            "project":  self.project.name,
            "nb_nodes": self.G.number_of_nodes(),
            "nb_edges": self.G.number_of_edges(),
            "nodes":    nodes_sample,
            "edges":    edges_sample,
            "warnings": self.project.parsing_warnings[:10],
        }, indent=2, ensure_ascii=False)

    # ------------------------------------------------------------------
    # EXPORT
    # ------------------------------------------------------------------

    def to_dict(self) -> Dict[str, Any]:
        """Sérialise le graphe en dict JSON-compatible."""
        return {
            "nodes": [
                {"id": n, **d}
                for n, d in self.G.nodes(data=True)
            ],
            "edges": [
                {"source": u, "target": v, **d}
                for u, v, d in self.G.edges(data=True)
            ],
        }

    def to_json(self, indent: int = 2) -> str:
        """Sérialise le graphe en JSON."""
        return json.dumps(self.to_dict(), indent=indent,
                          default=str, ensure_ascii=False)

    def draw(
        self,
        output_path: Optional[str] = None,
        figsize: Tuple[int, int] = (14, 10),
    ) -> None:
        """
        Visualise le graphe avec matplotlib (optionnel).
        Couleurs par type d'élément.
        """
        try:
            import matplotlib.pyplot as plt
        except ImportError:
            logger.warning("matplotlib absent : pip install matplotlib")
            return

        COLOR_MAP = {
            "wall":    "#4A90D9",
            "column":  "#E74C3C",
            "beam":    "#F39C12",
            "slab":    "#2ECC71",
            "footing": "#8E44AD",
            "opening": "#95A5A6",
            "unknown": "#BDC3C7",
        }
        EDGE_STYLE = {
            EdgeType.STRUCTURAL_SUPPORT.value: ("red",    2.0, "→"),
            EdgeType.PHYSICAL_ADJACENCY.value: ("gray",   1.0, "-"),
            EdgeType.LOGICAL_CHILD.value:      ("blue",   1.0, "⊂"),
            EdgeType.LOAD_PATH.value:          ("orange", 1.5, "↓"),
        }

        node_colors = [
            COLOR_MAP.get(self.G.nodes[n].get("type", "unknown"), "#BDC3C7")
            for n in self.G.nodes()
        ]
        labels = {
            n: f"{self.G.nodes[n].get('type','?')[:3]}\n{self.G.nodes[n].get('name','')[:10]}"
            for n in self.G.nodes()
        }

        fig, ax = plt.subplots(figsize=figsize)
        pos = nx.spring_layout(self.G, seed=42)

        nx.draw_networkx_nodes(self.G, pos, node_color=node_colors,
                               node_size=800, ax=ax, alpha=0.9)
        nx.draw_networkx_labels(self.G, pos, labels=labels,
                                font_size=6, ax=ax)

        for etype_val, (color, width, _) in EDGE_STYLE.items():
            edges = [
                (u, v) for u, v, d in self.G.edges(data=True)
                if d.get("type") == etype_val
            ]
            if edges:
                nx.draw_networkx_edges(self.G, pos, edgelist=edges,
                                       edge_color=color, width=width,
                                       arrows=True, ax=ax)

        ax.set_title(f"IONA — {self.project.name}", fontsize=14)
        ax.axis("off")
        plt.tight_layout()

        if output_path:
            plt.savefig(output_path, dpi=150, bbox_inches="tight")
            logger.info(f"Graphe sauvegardé : {output_path}")
        else:
            plt.show()

    # ------------------------------------------------------------------
    # REPRÉSENTATION
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        return (
            f"ProjectGraph({self.project.name} | "
            f"{self.G.number_of_nodes()} nodes | "
            f"{self.G.number_of_edges()} edges)"
        )


# ===========================================================================
# GRAPH ANALYZER — couche d'analyse séparée (SRP)
# ===========================================================================

class GraphAnalyzer:
    """
    Couche d'analyse séparée du graphe.
    Principe SRP : ProjectGraph construit, GraphAnalyzer analyse.

    Usage :
        graph    = ProjectGraph(project)
        analyzer = GraphAnalyzer(graph)
        report   = analyzer.check_load_continuity()
    """

    def __init__(self, graph: ProjectGraph):
        self.graph = graph

    def check_load_continuity(self) -> List[str]:
        """
        Vérifie que chaque colonne est liée à une semelle via la chaîne de charge.
        Retourne la liste des anomalies.
        """
        anomalies: List[str] = []
        for col in self.graph.project.columns:
            path = self.graph.load_path(str(col.id))
            if not path.is_complete:
                anomalies.append(
                    f"Rupture de chaîne de charge : '{col.name}' "
                    f"({len(path.path_nodes)} nœuds traversés, semelle non atteinte)"
                )
        return anomalies

    def check_slab_thickness(self, min_mm: float = 100.0, max_mm: float = 400.0) -> List[str]:
        """Signale les dalles dont l'épaisseur est hors bornes."""
        anomalies: List[str] = []
        for slab in self.graph.project.slabs:
            t = slab.section.thickness_mm
            if t is None:
                anomalies.append(f"Dalle '{slab.name}' : épaisseur non renseignée")
            elif t < min_mm:
                anomalies.append(f"Dalle '{slab.name}' : épaisseur {t:.0f} mm < {min_mm:.0f} mm (EC2 min)")
            elif t > max_mm:
                anomalies.append(f"Dalle '{slab.name}' : épaisseur {t:.0f} mm > {max_mm:.0f} mm (suspect)")
        return anomalies

    def check_column_sections(self, min_b_mm: float = 200.0) -> List[str]:
        """Signale les colonnes dont la section est inférieure au minimum EC2."""
        anomalies: List[str] = []
        for col in self.graph.project.columns:
            b = col.section.width_mm
            h = col.section.height_mm
            if b and b < min_b_mm:
                anomalies.append(
                    f"Poteau '{col.name}' : b={b:.0f} mm < {min_b_mm:.0f} mm (EC2 §9.5)"
                )
            if h and h < min_b_mm:
                anomalies.append(
                    f"Poteau '{col.name}' : h={h:.0f} mm < {min_b_mm:.0f} mm (EC2 §9.5)"
                )
        return anomalies

    def full_report(self) -> Dict[str, Any]:
        """Produit un rapport texte complet des anomalies détectées."""
        load  = self.check_load_continuity()
        slab  = self.check_slab_thickness()
        cols  = self.check_column_sections()
        colls = self.graph.detect_collisions()

        total = len(load) + len(slab) + len(cols) + len(colls)

        return {
            "project":             self.graph.project.name,
            "total_anomalies":     total,
            "load_continuity":     load,
            "slab_thickness":      slab,
            "column_sections":     cols,
            "collisions":          [c.message for c in colls],
            "verdict":             "CONFORME" if total == 0 else f"{total} ANOMALIE(S)",
        }


# ===========================================================================
# AUTO-TEST — python project_graph.py
# ===========================================================================
if __name__ == "__main__":
    from uuid import uuid4 as _uuid4
    from iona.core.models import (
        IonaProject, Column, Beam, Footing, IonaEdge,
        MaterialProperties, MaterialType, SectionProperties,
        BoundingBox, Point3D, EdgeType, TraceabilityLog, SourceFormat,
    )

    print("\n=== ProjectGraph — Test ===\n")

    if not NX_AVAILABLE:
        print("❌ NetworkX absent — installez : pip install networkx")
        exit(1)

    # Projet fictif
    projet = IonaProject(name="Test R+1 Cotonou")

    col = Column(
        name      = "Poteau P1",
        section   = SectionProperties(width_mm=300, height_mm=300),
        material  = MaterialProperties(
            material_type=MaterialType.REINFORCED_CONCRETE,
            grade="C25/30", fck_mpa=25.0
        ),
        axial_force_kn = 800.0,
        confidence     = 0.90,
        bounding_box   = BoundingBox(
            min_pt=Point3D(x=0, y=0, z=0),
            max_pt=Point3D(x=300, y=300, z=3000)
        ),
    )

    beam = Beam(
        name    = "Poutre P1",
        span_mm = 5000,
        section = SectionProperties(width_mm=250, height_mm=450),
        confidence = 0.80,
        bounding_box = BoundingBox(
            min_pt=Point3D(x=0, y=0, z=3000),
            max_pt=Point3D(x=5000, y=250, z=3450)
        ),
    )

    footing = Footing(
        name            = "Semelle S1",
        soil_bearing_kpa= 150.0,
        section         = SectionProperties(width_mm=1200, height_mm=1200),
        confidence      = 0.85,
        bounding_box    = BoundingBox(
            min_pt=Point3D(x=-450, y=-450, z=-300),
            max_pt=Point3D(x=750, y=750, z=0)
        ),
    )

    projet.columns.append(col)
    projet.beams.append(beam)
    projet.footings.append(footing)
    projet.edges.append(IonaEdge(
        source_id=col.id, target_id=footing.id,
        edge_type=EdgeType.STRUCTURAL_SUPPORT, weight=800.0
    ))
    projet.edges.append(IonaEdge(
        source_id=beam.id, target_id=col.id,
        edge_type=EdgeType.LOAD_PATH, weight=200.0
    ))

    graph    = ProjectGraph(projet)
    analyzer = GraphAnalyzer(graph)

    print(f"  {graph}")
    print("\n  Rapport anomalies :")
    report = analyzer.full_report()
    for k, v in report.items():
        print(f"    {k:<22} : {v}")

    print("\n  Chemin de charge Poteau P1 :")
    path = graph.load_path(str(col.id))
    print(f"    Labels  : {path.path_labels}")
    print(f"    Complet : {path.is_complete}")
    print(f"    Charge  : {path.total_load_kn} kN")

    print("\n  ✅ project_graph.py OK\n")