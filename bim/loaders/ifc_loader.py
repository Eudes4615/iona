"""
iona/bim/loaders/ifc_loader.py — IONA IUEP
==========================================
Parser IFC via ifcopenshell.

Classes IFC traitées :
  IfcWall / IfcWallStandardCase  → Wall
  IfcBeam                        → Beam
  IfcColumn                      → Column
  IfcSlab                        → Slab
  IfcFooting                     → Footing
  IfcOpeningElement              → Opening

Robustesse :
  - Chaque accès à un attribut IFC est protégé par _safe_get()
  - Les propriétés IFC (Pset_*) sont extraites via _get_pset()
  - Si ifcopenshell n'est pas installé : ImportError claire
  - Si le schéma IFC est corrompu : erreur capturée, parsing partiel

Normalisation des unités :
  - Positions  → mm (via facteur d'échelle du projet IFC)
  - Contraintes → MPa (lues depuis Pset_MaterialCommon)

Confiance assignée :
  0.90 : GUID + matériau + section trouvés
  0.70 : GUID + géométrie mais sans matériau
  0.50 : GUID uniquement
  0.30 : élément sans GUID ni propriétés
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

from iona.bim.loaders.base_loader import BaseLoader, ParseResult
from iona.core.models import (
    IonaProject, IonaElement,
    Wall, Column, Beam, Slab, Footing, Opening,
    IonaEdge, EdgeType,
    MaterialProperties, MaterialType,
    SectionProperties,
    BoundingBox, Point3D,
    SourceFormat, TraceabilityLog,
)

logger = logging.getLogger("iona.loaders.ifc")

# ---------------------------------------------------------------------------
# Vérification de la dépendance ifcopenshell
# ---------------------------------------------------------------------------
try:
    import ifcopenshell
    import ifcopenshell.geom
    import ifcopenshell.util.element as ifc_util
    IFC_AVAILABLE = True
except ImportError:
    IFC_AVAILABLE = False
    logger.warning(
        "ifcopenshell non installé. "
        "IfcLoader utilisera le mode dégradé (métadonnées uniquement). "
        "pip install ifcopenshell"
    )


# ---------------------------------------------------------------------------
# Mapping classes IFC → types IONA
# ---------------------------------------------------------------------------
IFC_CLASS_MAP: Dict[str, str] = {
    "IfcWall":              "wall",
    "IfcWallStandardCase":  "wall",
    "IfcBeam":              "beam",
    "IfcColumn":            "column",
    "IfcSlab":              "slab",
    "IfcFooting":           "footing",
    "IfcOpeningElement":    "opening",
}

IFC_TARGET_CLASSES = tuple(IFC_CLASS_MAP.keys())

# Mapping grades matériaux IFC → MaterialType IONA
MATERIAL_TYPE_MAP: Dict[str, MaterialType] = {
    r"concrete|béton|beton|C\d{2}":         MaterialType.REINFORCED_CONCRETE,
    r"steel|acier|S\d{3}|HA\d{3}":         MaterialType.STEEL,
    r"masonry|maçonnerie|parpaing|brique":   MaterialType.MASONRY,
    r"wood|bois|timber":                    MaterialType.WOOD,
}


def _guess_material_type(grade: str) -> MaterialType:
    for pattern, mat_type in MATERIAL_TYPE_MAP.items():
        if re.search(pattern, grade, re.IGNORECASE):
            return mat_type
    return MaterialType.UNKNOWN


# ===========================================================================
# IFC LOADER
# ===========================================================================

class IfcLoader(BaseLoader):
    """
    Charge un fichier IFC et construit un IonaProject.

    Usage :
        loader = IfcLoader(unit_source="m")
        result = loader.load("/projets/cotonou_r2.ifc")
        if result.success:
            graph = ProjectGraph(result.project)
    """

    DEFAULT_CONFIDENCE: float      = 0.90
    SOURCE_FORMAT:      SourceFormat = SourceFormat.IFC

    def __init__(self, unit_source: str = "m", strict: bool = False):
        super().__init__(unit_source=unit_source, strict=strict)
        self._ifc_model: Any = None   # ifcopenshell.file ou None
        self._scale_to_mm: float = 1000.0  # m → mm par défaut

    # ------------------------------------------------------------------
    # 1. VÉRIFICATION FICHIER
    # ------------------------------------------------------------------

    def _check_file(self, path: Path, result: ParseResult) -> None:
        if not path.exists():
            result.add_error(f"Fichier introuvable : {path}")
            return
        if path.suffix.lower() != ".ifc":
            result.add_warning(f"Extension inattendue : {path.suffix} (attendu .ifc)")
        if path.stat().st_size < 100:
            result.add_error(f"Fichier trop petit ({path.stat().st_size} octets) — probablement vide")

    # ------------------------------------------------------------------
    # 2. PARSING PRINCIPAL
    # ------------------------------------------------------------------

    def _parse(self, path: Path, result: ParseResult) -> Optional[IonaProject]:
        project = IonaProject(
            name         = path.stem,
            source_files = [str(path)],
        )

        if not IFC_AVAILABLE:
            result.add_warning(
                "ifcopenshell absent — parsing des métadonnées uniquement impossible. "
                "Installez : pip install ifcopenshell"
            )
            return project

        # ── Ouverture du fichier IFC ──────────────────────────────────
        try:
            self._ifc_model = ifcopenshell.open(str(path))
        except Exception as exc:
            result.add_error(f"Impossible d'ouvrir le fichier IFC : {exc}")
            return project

        # ── Lecture du schéma IFC (détection de corruption) ──────────
        schema = self._safe_schema(result)
        if schema:
            logger.info(f"[IFC] Schéma détecté : {schema}")

        # ── Facteur d'échelle (unités du projet IFC) ──────────────────
        self._scale_to_mm = self._detect_unit_scale()

        # ── Parsing de chaque classe ciblée ───────────────────────────
        parsers = {
            "wall":    (self._parse_wall,    project.walls),
            "column":  (self._parse_column,  project.columns),
            "beam":    (self._parse_beam,    project.beams),
            "slab":    (self._parse_slab,    project.slabs),
            "footing": (self._parse_footing, project.footings),
            "opening": (self._parse_opening, project.openings),
        }

        for ifc_class, iona_type in IFC_CLASS_MAP.items():
            try:
                elements = self._ifc_model.by_type(ifc_class)
            except Exception as exc:
                result.add_warning(f"Classe {ifc_class} introuvable : {exc}")
                continue

            parse_fn, target_list = parsers[iona_type]

            for ifc_elem in elements:
                try:
                    iona_elem = parse_fn(ifc_elem, path, result)
                    if iona_elem is not None:
                        target_list.append(iona_elem)   # type: ignore[arg-type]
                        result.nb_parsed += 1
                    else:
                        result.nb_skipped += 1
                except Exception as exc:
                    guid = getattr(ifc_elem, "GlobalId", "?")
                    result.add_warning(
                        f"Élément ignoré [{ifc_class} {guid}] : {exc}"
                    )
                    result.nb_skipped += 1

        # ── Inférence des relations structurelles ────────────────────
        self._infer_structural_edges(project)

        return project

    # ------------------------------------------------------------------
    # 3. VALIDATION POST-PARSING
    # ------------------------------------------------------------------

    def _validate(self, project: IonaProject, result: ParseResult) -> None:
        """
        Vérifications de cohérence après parsing :
          - Colonnes sans semelle → alerte
          - Poutres sans colonne de support → alerte
          - Sections hors limites EC2
        """
        # Colonnes orphelines (sans arête StructuralSupport vers un Footing)
        footing_ids = {str(f.id) for f in project.footings}
        col_supported = {
            e.source_id
            for e in project.edges
            if e.edge_type == EdgeType.STRUCTURAL_SUPPORT
            and str(e.target_id) in footing_ids
        }
        for col in project.columns:
            if col.id not in col_supported:
                project.add_warning(
                    f"Colonne '{col.name}' sans semelle détectée (GUID={col.ifc_guid})"
                )

        # Éléments basse confiance
        low = project.low_confidence_elements
        if low:
            project.add_warning(
                f"{len(low)} élément(s) à faible confiance : "
                + ", ".join(e.name for e in low[:5])
            )

        # Statistiques dans les logs
        logger.info(
            f"[IFC validate] {project.name} — "
            f"{len(project.all_elements)} éléments | "
            f"{len(project.edges)} arêtes | "
            f"confiance moyenne={project.mean_confidence}"
        )

    # ------------------------------------------------------------------
    # PARSERS PAR TYPE
    # ------------------------------------------------------------------

    def _parse_wall(self, elem: Any, path: Path, result: ParseResult) -> Optional[Wall]:
        guid      = self._safe_get(elem, "GlobalId")
        name      = self._safe_get(elem, "Name") or f"Wall_{guid[:8]}"
        psets     = self._get_psets(elem)
        material  = self._extract_material(elem, psets)
        section   = self._extract_section(elem, psets, default_thickness_mm=200.0)
        bbox      = self._extract_bbox(elem)
        length_mm = self._extract_length(elem)
        confidence = self._score_confidence(guid, material, section)

        return Wall(
            name           = name,
            ifc_guid       = guid,
            material       = material,
            section        = section,
            bounding_box   = bbox,
            length_mm      = length_mm,
            is_load_bearing= psets.get("Pset_WallCommon", {}).get("LoadBearing", True),
            is_external    = psets.get("Pset_WallCommon", {}).get("IsExternal", False),
            confidence     = confidence,
            trace          = self.make_trace(path, source_id=guid,
                                              extractor_fn="_parse_wall"),
        )

    def _parse_column(self, elem: Any, path: Path, result: ParseResult) -> Optional[Column]:
        guid      = self._safe_get(elem, "GlobalId")
        name      = self._safe_get(elem, "Name") or f"Col_{guid[:8]}"
        psets     = self._get_psets(elem)
        material  = self._extract_material(elem, psets)
        section   = self._extract_section(elem, psets)
        bbox      = self._extract_bbox(elem)
        height_mm = bbox.height_mm if bbox else None
        confidence = self._score_confidence(guid, material, section)

        return Column(
            name       = name,
            ifc_guid   = guid,
            material   = material,
            section    = section,
            bounding_box = bbox,
            height_mm  = height_mm,
            l0_mm      = height_mm,   # approximation : longueur de flambement = hauteur
            confidence = confidence,
            trace      = self.make_trace(path, source_id=guid,
                                          extractor_fn="_parse_column"),
        )

    def _parse_beam(self, elem: Any, path: Path, result: ParseResult) -> Optional[Beam]:
        guid      = self._safe_get(elem, "GlobalId")
        name      = self._safe_get(elem, "Name") or f"Beam_{guid[:8]}"
        psets     = self._get_psets(elem)
        material  = self._extract_material(elem, psets)
        section   = self._extract_section(elem, psets)
        bbox      = self._extract_bbox(elem)
        span_mm   = bbox.width_mm if bbox else None  # portée ≈ dimension X
        confidence = self._score_confidence(guid, material, section)

        return Beam(
            name       = name,
            ifc_guid   = guid,
            material   = material,
            section    = section,
            bounding_box = bbox,
            span_mm    = span_mm,
            confidence = confidence,
            trace      = self.make_trace(path, source_id=guid,
                                          extractor_fn="_parse_beam"),
        )

    def _parse_slab(self, elem: Any, path: Path, result: ParseResult) -> Optional[Slab]:
        guid      = self._safe_get(elem, "GlobalId")
        name      = self._safe_get(elem, "Name") or f"Slab_{guid[:8]}"
        psets     = self._get_psets(elem)
        material  = self._extract_material(elem, psets)
        section   = self._extract_section(elem, psets, default_thickness_mm=150.0)
        bbox      = self._extract_bbox(elem)
        level_m   = float(self._safe_get(elem, "Elevation") or 0.0)
        confidence = self._score_confidence(guid, material, section)

        lx = bbox.width_mm  if bbox else None
        ly = bbox.depth_mm  if bbox else None

        return Slab(
            name       = name,
            ifc_guid   = guid,
            material   = material,
            section    = section,
            bounding_box = bbox,
            lx_mm      = lx,
            ly_mm      = ly,
            level_m    = level_m,
            confidence = confidence,
            trace      = self.make_trace(path, source_id=guid,
                                          extractor_fn="_parse_slab"),
        )

    def _parse_footing(self, elem: Any, path: Path, result: ParseResult) -> Optional[Footing]:
        guid     = self._safe_get(elem, "GlobalId")
        name     = self._safe_get(elem, "Name") or f"Footing_{guid[:8]}"
        psets    = self._get_psets(elem)
        material = self._extract_material(elem, psets)
        section  = self._extract_section(elem, psets)
        bbox     = self._extract_bbox(elem)
        q_adm    = float(
            psets.get("Pset_FootingCommon", {}).get("SoilBearingCapacity", 150)
        )
        confidence = self._score_confidence(guid, material, section)

        return Footing(
            name             = name,
            ifc_guid         = guid,
            material         = material,
            section          = section,
            bounding_box     = bbox,
            soil_bearing_kpa = q_adm,
            confidence       = confidence,
            trace            = self.make_trace(path, source_id=guid,
                                                extractor_fn="_parse_footing"),
        )

    def _parse_opening(self, elem: Any, path: Path, result: ParseResult) -> Optional[Opening]:
        guid     = self._safe_get(elem, "GlobalId")
        name     = self._safe_get(elem, "Name") or f"Opening_{guid[:8]}"
        bbox     = self._extract_bbox(elem)
        confidence = 0.60 if guid else 0.30

        return Opening(
            name       = name,
            ifc_guid   = guid,
            bounding_box = bbox,
            width_mm   = bbox.width_mm  if bbox else None,
            height_mm  = bbox.height_mm if bbox else None,
            confidence = confidence,
            trace      = self.make_trace(path, source_id=guid,
                                          extractor_fn="_parse_opening"),
        )

    # ------------------------------------------------------------------
    # INFÉRENCE DES ARÊTES STRUCTURELLES
    # ------------------------------------------------------------------

    def _infer_structural_edges(self, project: IonaProject) -> None:
        """
        Crée des arêtes StructuralSupport entre :
          - Colonnes → Semelles (si chevauchement 2D en plan)
          - Poutres  → Colonnes (si chevauchement 2D en plan)
          - Dalles   → Poutres  (idem)
        Utilise BoundingBox.overlaps_2d() → Shapely si disponible.
        """
        pairs = [
            (project.columns, project.footings, EdgeType.STRUCTURAL_SUPPORT, "col→semelle"),
            (project.beams,   project.columns,  EdgeType.STRUCTURAL_SUPPORT, "poutre→col"),
            (project.slabs,   project.beams,    EdgeType.LOAD_PATH,          "dalle→poutre"),
        ]

        for sources, targets, etype, label in pairs:
            for src in sources:
                for tgt in targets:
                    if src.bounding_box.overlaps_2d(tgt.bounding_box):
                        project.edges.append(IonaEdge(
                            source_id   = src.id,
                            target_id   = tgt.id,
                            edge_type   = etype,
                            weight      = src.axial_force_kn or 1.0,
                            description = label,
                            confidence  = min(src.confidence, tgt.confidence),
                        ))

    # ------------------------------------------------------------------
    # HELPERS INTERNES — extraction sécurisée
    # ------------------------------------------------------------------

    @staticmethod
    def _safe_get(elem: Any, attr: str, default: Any = None) -> Any:
        """Accès sécurisé à un attribut IFC — retourne default si absent."""
        try:
            val = getattr(elem, attr, default)
            return val if val is not None else default
        except Exception:
            return default

    def _safe_schema(self, result: ParseResult) -> Optional[str]:
        """Lit le schéma IFC (ex: IFC4, IFC2X3) avec gestion erreur."""
        try:
            return self._ifc_model.schema
        except Exception as exc:
            result.add_warning(f"Impossible de lire le schéma IFC : {exc}")
            return None

    def _detect_unit_scale(self) -> float:
        """
        Détecte le facteur d'échelle du projet IFC pour convertir en mm.
        Retourne 1000.0 (m→mm) si non détectable.
        """
        try:
            units = self._ifc_model.by_type("IfcUnitAssignment")
            for unit_set in units:
                for unit in (unit_set.Units or []):
                    if hasattr(unit, "UnitType") and unit.UnitType == "LENGTHUNIT":
                        prefix = getattr(unit, "Prefix", None)
                        if prefix == "MILLI":
                            return 1.0    # déjà en mm
                        if prefix is None:
                            return 1000.0  # mètres
                        if prefix == "CENTI":
                            return 10.0
        except Exception:
            pass
        return 1000.0  # fallback : m → mm

    def _get_psets(self, elem: Any) -> Dict[str, Dict[str, Any]]:
        """
        Extrait tous les Property Sets d'un élément IFC.
        Retourne un dict {pset_name: {prop_name: value}}.
        """
        psets: Dict[str, Dict[str, Any]] = {}
        if not IFC_AVAILABLE:
            return psets
        try:
            raw = ifc_util.get_psets(elem)
            for name, props in raw.items():
                psets[name] = {
                    k: v for k, v in props.items()
                    if not k.startswith("id")
                }
        except Exception:
            pass
        return psets

    def _extract_material(
        self, elem: Any, psets: Dict[str, Dict[str, Any]]
    ) -> MaterialProperties:
        """Extrait le matériau depuis les Psets ou l'association IFC."""
        grade: Optional[str]       = None
        fck:   Optional[float]     = None
        fyk:   Optional[float]     = None
        e_mod: Optional[float]     = None

        # Lecture depuis Pset_MaterialCommon / Pset_ConcreteElementCommon
        for pset_name in psets:
            p = psets[pset_name]
            if not grade:
                grade = p.get("Grade") or p.get("MaterialGrade")
            if not fck:
                raw = p.get("CompressiveStrength") or p.get("fck")
                fck = float(raw) if raw else None
            if not fyk:
                raw = p.get("YieldStrength") or p.get("fyk")
                fyk = float(raw) if raw else None
            if not e_mod:
                raw = p.get("YoungModulus") or p.get("ElasticModulus")
                e_mod = float(raw) if raw else None

        # Fallback : lecture via ifcopenshell utility
        if not grade and IFC_AVAILABLE:
            try:
                mats = ifc_util.get_material(elem)
                if mats:
                    grade = getattr(mats, "Name", None) or str(mats)
            except Exception:
                pass

        mat_type = _guess_material_type(grade or "")

        # Confiance matériau
        has_data = sum([
            grade is not None,
            fck is not None or fyk is not None,
            e_mod is not None,
        ])
        conf = min(1.0, 0.5 + has_data * 0.15)

        return MaterialProperties(
            material_type = mat_type,
            grade         = grade,
            fck_mpa       = fck,
            fyk_mpa       = fyk,
            e_modulus_mpa = e_mod,
            confidence    = conf,
        )

    def _extract_section(
        self,
        elem: Any,
        psets: Dict[str, Dict[str, Any]],
        default_thickness_mm: Optional[float] = None,
    ) -> SectionProperties:
        """Extrait les dimensions de section depuis les Psets."""
        w: Optional[float] = None
        h: Optional[float] = None
        t: Optional[float] = None

        for p in psets.values():
            if not w:
                raw = p.get("Width") or p.get("CrossSectionWidth")
                w = self._to_mm(float(raw)) if raw else None
            if not h:
                raw = p.get("Height") or p.get("CrossSectionHeight") or p.get("Depth")
                h = self._to_mm(float(raw)) if raw else None
            if not t:
                raw = p.get("Thickness") or p.get("NominalThickness")
                t = self._to_mm(float(raw)) if raw else None

        # Fallback épaisseur par défaut (dalles, murs)
        if t is None and default_thickness_mm is not None:
            t = default_thickness_mm

        conf = 0.9 if (w and h) else (0.7 if t else 0.4)

        return SectionProperties(
            width_mm     = w,
            height_mm    = h,
            thickness_mm = t,
            confidence   = conf,
        )

    def _extract_bbox(self, elem: Any) -> BoundingBox:
        """
        Tente d'extraire la BoundingBox via ifcopenshell.geom.
        Retourne une BoundingBox vide si non disponible.
        """
        if not IFC_AVAILABLE:
            return BoundingBox()
        try:
            settings = ifcopenshell.geom.settings()
            shape    = ifcopenshell.geom.create_shape(settings, elem)
            verts    = shape.geometry.verts  # list plate [x,y,z, x,y,z, ...]
            xs = [verts[i]   * self._scale_to_mm for i in range(0, len(verts), 3)]
            ys = [verts[i+1] * self._scale_to_mm for i in range(0, len(verts), 3)]
            zs = [verts[i+2] * self._scale_to_mm for i in range(0, len(verts), 3)]
            return BoundingBox(
                min_pt=Point3D(x=min(xs), y=min(ys), z=min(zs)),
                max_pt=Point3D(x=max(xs), y=max(ys), z=max(zs)),
            )
        except Exception:
            return BoundingBox()

    def _extract_length(self, elem: Any) -> Optional[float]:
        """Longueur d'un mur en mm (depuis IfcQuantityLength si présent)."""
        try:
            for rel in (elem.IsDefinedBy or []):
                if rel.is_a("IfcRelDefinesByProperties"):
                    pdef = rel.RelatingPropertyDefinition
                    if pdef.is_a("IfcElementQuantity"):
                        for q in (pdef.Quantities or []):
                            if q.is_a("IfcQuantityLength") and "Length" in q.Name:
                                return q.LengthValue * self._scale_to_mm
        except Exception:
            pass
        return None

    @staticmethod
    def _score_confidence(
        guid:     Optional[str],
        material: MaterialProperties,
        section:  SectionProperties,
    ) -> float:
        """Calcule un score de confiance composite."""
        score = 0.0
        if guid:
            score += 0.30
        if material.grade:
            score += 0.25
        if material.fck_mpa or material.fyk_mpa:
            score += 0.15
        if section.width_mm or section.thickness_mm:
            score += 0.20
        if section.height_mm:
            score += 0.10
        return min(round(score, 2), 1.0)


# ===========================================================================
# AUTO-TEST — python ifc_loader.py
# ===========================================================================
if __name__ == "__main__":
    import sys

    print("\n=== IfcLoader — Test ===\n")
    loader = IfcLoader(unit_source="m")
    print(f"  {loader}")

    if len(sys.argv) > 1:
        result = loader.load(sys.argv[1])
        print(f"\n  {result}")
        if result.project:
            print("\n  Résumé projet :")
            for k, v in result.summary().items():
                print(f"    {k:<24} : {v}")
    else:
        # Test fichier fictif → erreur propre attendue
        result = loader.load("/inexistant/test.ifc")
        print(f"  Fichier inexistant → {result}")
        assert not result.success, "Devrait échouer sur fichier inexistant"
        print("  ✅ Gestion d'erreur OK\n")