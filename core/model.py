"""
iona/core/models.py — IONA Unified Engineering Parser (IUEP)
============================================================
Schémas de données rigoureux — philosophie "Data-First".

Règles absolues :
  1. Toute valeur numérique de longueur est en MILLIMÈTRES
  2. Toute contrainte mécanique est en MPa
  3. Toute force est en kN
  4. Chaque élément porte un score de confiance [0.0 → 1.0]
  5. Chaque propriété est traçable jusqu'à son fichier source

Hiérarchie :
  TraceabilityLog      ← origine de chaque propriété
  Point3D / BoundingBox ← géométrie normalisée (mm)
  MaterialProperties   ← matériau + résistances
  SectionProperties    ← dimensions transversales
  IonaElement          ← base commune (ABC via Pydantic)
    ├── Wall
    ├── Column
    ├── Beam
    ├── Slab
    ├── Footing
    └── Opening
  IonaEdge             ← relation typée entre deux éléments
  IonaProject          ← conteneur du projet complet

Dépendances :
  pip install pydantic shapely
"""

from __future__ import annotations

import math
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID, uuid4
from datetime import datetime, timezone

try:
    from pydantic import BaseModel, Field, model_validator
except ImportError:
    raise ImportError("Pydantic v2 requis : pip install pydantic")

try:
    from shapely.geometry import Polygon as ShapelyPolygon
    SHAPELY_AVAILABLE = True
except ImportError:
    SHAPELY_AVAILABLE = False


# ===========================================================================
# ÉNUMÉRATIONS
# ===========================================================================

class ElementType(str, Enum):
    WALL    = "wall"
    COLUMN  = "column"
    BEAM    = "beam"
    SLAB    = "slab"
    FOOTING = "footing"
    OPENING = "opening"
    UNKNOWN = "unknown"


class MaterialType(str, Enum):
    CONCRETE            = "concrete"
    STEEL               = "steel"
    REINFORCED_CONCRETE = "reinforced_concrete"
    MASONRY             = "masonry"
    WOOD                = "wood"
    UNKNOWN             = "unknown"


class SourceFormat(str, Enum):
    IFC    = "ifc"
    DXF    = "dxf"
    PDF    = "pdf"
    JSON   = "json"
    MANUAL = "manual"


class ConfidenceLevel(str, Enum):
    HIGH   = "high"    # > 0.85
    MEDIUM = "medium"  # 0.60 – 0.85
    LOW    = "low"     # < 0.60


class EdgeType(str, Enum):
    """
    Sémantique des relations dans le graphe structural.

    StructuralSupport  : transmission de charges verticales/horizontales
    PhysicalAdjacency  : contiguïté géométrique (deux éléments se touchent)
    LogicalChild       : appartenance (fenêtre → mur, ouverture → dalle)
    LoadPath           : chemin de charge explicitement modélisé (descente)
    """
    STRUCTURAL_SUPPORT = "StructuralSupport"
    PHYSICAL_ADJACENCY = "PhysicalAdjacency"
    LOGICAL_CHILD      = "LogicalChild"
    LOAD_PATH          = "LoadPath"


class UnitSystem(str, Enum):
    """Système d'unités source — normalisé en mm/kN/MPa en interne."""
    MM  = "mm"
    CM  = "cm"
    M   = "m"
    IN  = "in"
    FT  = "ft"


# ===========================================================================
# CONSTANTES DE CONVERSION → MILLIMÈTRES
# ===========================================================================
UNIT_TO_MM: Dict[str, float] = {
    "mm": 1.0,
    "cm": 10.0,
    "m":  1000.0,
    "in": 25.4,
    "ft": 304.8,
}


def to_mm(value: float, unit: str = "mm") -> float:
    """Convertit une longueur vers les millimètres."""
    factor = UNIT_TO_MM.get(unit.lower(), 1.0)
    return round(value * factor, 4)


# ===========================================================================
# TRAÇABILITÉ — immuable, obligatoire
# ===========================================================================

class TraceabilityLog(BaseModel):
    """
    Enregistre l'origine exacte d'un élément ou d'une propriété.

    Chaque valeur extraite d'un fichier source doit être accompagnée
    d'un TraceabilityLog permettant de retrouver :
      - le fichier source exact
      - la ligne ou l'identifiant dans ce fichier
      - la fonction Python qui a produit la valeur
      - l'horodatage de l'extraction

    model_config frozen = True → immuable après création.
    """
    source_file:    str
    source_format:  SourceFormat
    source_line:    Optional[int] = None
    source_id:      Optional[str] = None   # GUID IFC, handle DXF, etc.
    parser_version: str           = "IUEP-v2.0"
    extracted_at:   datetime      = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    extractor_fn:   Optional[str] = None   # ex: "ifc_loader.parse_column"

    model_config = {"frozen": True}


# ===========================================================================
# GÉOMÉTRIE — tout en millimètres
# ===========================================================================

class Point3D(BaseModel):
    """Point dans l'espace 3D en millimètres."""
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0

    def to_tuple(self) -> Tuple[float, float, float]:
        return (self.x, self.y, self.z)

    def to_2d(self) -> Tuple[float, float]:
        return (self.x, self.y)

    def distance_to(self, other: "Point3D") -> float:
        return math.sqrt(
            (self.x - other.x) ** 2 +
            (self.y - other.y) ** 2 +
            (self.z - other.z) ** 2
        )

    @classmethod
    def from_tuple(cls, t: Tuple[float, float, float]) -> "Point3D":
        return cls(x=t[0], y=t[1], z=t[2])


class BoundingBox(BaseModel):
    """Boîte englobante 3D en millimètres."""
    min_pt: Point3D = Field(default_factory=Point3D)
    max_pt: Point3D = Field(default_factory=Point3D)

    @property
    def width_mm(self) -> float:
        return abs(self.max_pt.x - self.min_pt.x)

    @property
    def depth_mm(self) -> float:
        return abs(self.max_pt.y - self.min_pt.y)

    @property
    def height_mm(self) -> float:
        return abs(self.max_pt.z - self.min_pt.z)

    @property
    def volume_m3(self) -> float:
        return (self.width_mm * self.depth_mm * self.height_mm) / 1_000_000_000.0

    @property
    def center(self) -> Point3D:
        return Point3D(
            x=(self.min_pt.x + self.max_pt.x) / 2,
            y=(self.min_pt.y + self.max_pt.y) / 2,
            z=(self.min_pt.z + self.max_pt.z) / 2,
        )

    @property
    def footprint_2d(self) -> Optional[Any]:
        """Retourne un polygone Shapely 2D si disponible."""
        if not SHAPELY_AVAILABLE:
            return None
        return ShapelyPolygon([
            (self.min_pt.x, self.min_pt.y),
            (self.max_pt.x, self.min_pt.y),
            (self.max_pt.x, self.max_pt.y),
            (self.min_pt.x, self.max_pt.y),
        ])

    def overlaps_2d(self, other: "BoundingBox") -> bool:
        """Vérifie si deux boîtes se chevauchent en plan."""
        if not SHAPELY_AVAILABLE:
            # Fallback AABB 2D
            return not (
                self.max_pt.x <= other.min_pt.x or
                self.min_pt.x >= other.max_pt.x or
                self.max_pt.y <= other.min_pt.y or
                self.min_pt.y >= other.max_pt.y
            )
        p1 = self.footprint_2d
        p2 = other.footprint_2d
        return p1 is not None and p2 is not None and p1.intersects(p2)


# ===========================================================================
# PROPRIÉTÉS PHYSIQUES
# ===========================================================================

class MaterialProperties(BaseModel):
    """Caractéristiques mécaniques et thermiques du matériau."""
    material_type:  MaterialType    = MaterialType.UNKNOWN
    grade:          Optional[str]   = None   # "C25/30", "S355", "HA500"
    fck_mpa:        Optional[float] = None   # résistance béton (MPa)
    fcd_mpa:        Optional[float] = None   # résistance de calcul béton
    fyk_mpa:        Optional[float] = None   # limite élastique acier
    fyd_mpa:        Optional[float] = None   # limite de calcul acier
    e_modulus_mpa:  Optional[float] = None   # module d'Young (MPa)
    density_kg_m3:  Optional[float] = None   # masse volumique (kg/m³)
    u_value:        Optional[float] = None   # conductance thermique W/m²K
    confidence:     float           = Field(default=1.0, ge=0.0, le=1.0)

    def is_concrete(self) -> bool:
        return self.material_type in (
            MaterialType.CONCRETE, MaterialType.REINFORCED_CONCRETE
        )


class SectionProperties(BaseModel):
    """Propriétés de la section transversale — tout en millimètres."""
    width_mm:     Optional[float] = None   # b — largeur
    height_mm:    Optional[float] = None   # h — hauteur
    thickness_mm: Optional[float] = None   # e — épaisseur (murs, dalles)
    area_mm2:     Optional[float] = None   # section nette
    iy_mm4:       Optional[float] = None   # moment d'inertie axe fort
    iz_mm4:       Optional[float] = None   # moment d'inertie axe faible
    wply_mm3:     Optional[float] = None   # module plastique
    profile_name: Optional[str]   = None   # "IPE200", "HEA300"
    confidence:   float           = Field(default=1.0, ge=0.0, le=1.0)

    def compute_area(self) -> Optional[float]:
        """Calcule l'aire si non renseignée."""
        if self.area_mm2 is not None:
            return self.area_mm2
        if self.width_mm and self.height_mm:
            return self.width_mm * self.height_mm
        return None


# ===========================================================================
# ÉLÉMENT DE BASE
# ===========================================================================

class IonaElement(BaseModel):
    """
    Schéma commun à tous les éléments structurels du modèle IONA.

    Toute sous-classe hérite de ce schéma et ajoute uniquement
    ce qui lui est spécifique.

    Invariants :
      - id           : UUID unique, auto-généré
      - element_type : discriminant obligatoire
      - confidence   : fiabilité de la donnée [0.0, 1.0]
      - trace        : origine de la donnée (fichier, ligne, fn)
    """
    # Identité
    id:           UUID          = Field(default_factory=uuid4)
    element_type: ElementType   = ElementType.UNKNOWN
    name:         str           = "Unnamed"
    ifc_guid:     Optional[str] = None
    layer:        Optional[str] = None   # calque DXF ou niveau IFC

    # Géométrie (mm)
    origin:       Point3D     = Field(default_factory=Point3D)
    bounding_box: BoundingBox = Field(default_factory=BoundingBox)
    geometry_wkt: Optional[str] = None   # WKT Shapely pour analyses 2D

    # Propriétés physiques
    material: MaterialProperties = Field(default_factory=MaterialProperties)
    section:  SectionProperties  = Field(default_factory=SectionProperties)

    # Charges (kN)
    dead_load_kn:   Optional[float] = None
    live_load_kn:   Optional[float] = None
    axial_force_kn: Optional[float] = None

    # Qualité de la donnée
    confidence:     float          = Field(default=0.5, ge=0.0, le=1.0)
    flags:          List[str]      = Field(default_factory=list)
    properties_raw: Dict[str, Any] = Field(default_factory=dict)

    # Traçabilité — immuable
    trace: Optional[TraceabilityLog] = None

    model_config = {"arbitrary_types_allowed": True}

    # ── Propriétés calculées ──────────────────────────────────────────

    @property
    def confidence_level(self) -> ConfidenceLevel:
        if self.confidence > 0.85:
            return ConfidenceLevel.HIGH
        if self.confidence > 0.60:
            return ConfidenceLevel.MEDIUM
        return ConfidenceLevel.LOW

    @property
    def is_certified(self) -> bool:
        """Donnée certifiée : confiance élevée + source IFC."""
        return (
            self.confidence >= 0.90 and
            self.trace is not None and
            self.trace.source_format == SourceFormat.IFC
        )

    # ── Méthodes ─────────────────────────────────────────────────────

    def add_flag(self, flag: str) -> None:
        """Ajoute un drapeau d'anomalie ex: 'suspect_thickness'."""
        if flag not in self.flags:
            self.flags.append(flag)

    def footprint(self) -> Optional[Any]:
        """Retourne le polygone Shapely 2D de l'empreinte au sol."""
        if self.geometry_wkt and SHAPELY_AVAILABLE:
            from shapely import wkt as shapely_wkt
            try:
                return shapely_wkt.loads(self.geometry_wkt)
            except Exception:
                pass
        return self.bounding_box.footprint_2d

    def to_node_attrs(self) -> Dict[str, Any]:
        """Sérialise l'élément en attributs de nœud NetworkX."""
        return {
            "id":           str(self.id),
            "type":         self.element_type.value,
            "name":         self.name,
            "ifc_guid":     self.ifc_guid,
            "confidence":   self.confidence,
            "conf_level":   self.confidence_level.value,
            "is_certified": self.is_certified,
            "material":     self.material.material_type.value,
            "grade":        self.material.grade,
            "fck_mpa":      self.material.fck_mpa,
            "u_value":      self.material.u_value,
            "width_mm":     self.section.width_mm,
            "height_mm":    self.section.height_mm,
            "thickness_mm": self.section.thickness_mm,
            "area_mm2":     self.section.compute_area(),
            "axial_kn":     self.axial_force_kn,
            "flags":        self.flags,
            "geometry_wkt": self.geometry_wkt,
            "source_file":  self.trace.source_file if self.trace else None,
            "source_id":    self.trace.source_id   if self.trace else None,
            "extractor_fn": self.trace.extractor_fn if self.trace else None,
        }


# ===========================================================================
# SOUS-CLASSES SPÉCIALISÉES
# ===========================================================================

class Wall(IonaElement):
    element_type:    ElementType    = ElementType.WALL
    is_load_bearing: bool           = True
    is_external:     bool           = True
    length_mm:       Optional[float]= None
    openings:        List[UUID]     = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_thickness(self) -> "Wall":
        t = self.section.thickness_mm
        if t is not None and t < 60:
            self.add_flag("thickness_suspect_lt_60mm")
        return self


class Column(IonaElement):
    element_type: ElementType     = ElementType.COLUMN
    height_mm:    Optional[float] = None
    l0_mm:        Optional[float] = None   # longueur de flambement

    @model_validator(mode="after")
    def _check_section(self) -> "Column":
        b = self.section.width_mm
        h = self.section.height_mm
        if b and h and (b < 150 or h < 150):
            self.add_flag("section_inferieure_minimum_ec2")
        return self


class Beam(IonaElement):
    element_type:  ElementType    = ElementType.BEAM
    span_mm:       Optional[float]= None
    start_node_id: Optional[UUID] = None
    end_node_id:   Optional[UUID] = None
    is_continuous: bool           = False

    @model_validator(mode="after")
    def _check_slenderness(self) -> "Beam":
        if self.span_mm and self.section.height_mm:
            slenderness = self.span_mm / self.section.height_mm
            if slenderness > 20:
                self.add_flag(f"slenderness_suspect_{slenderness:.1f}")
        return self


class Slab(IonaElement):
    element_type:   ElementType    = ElementType.SLAB
    lx_mm:          Optional[float]= None
    ly_mm:          Optional[float]= None
    is_prestressed: bool           = False
    level_m:        float          = 0.0

    @property
    def aspect_ratio(self) -> Optional[float]:
        if self.lx_mm and self.ly_mm and self.ly_mm > 0:
            return round(self.lx_mm / self.ly_mm, 3)
        return None

    @model_validator(mode="after")
    def _check_thickness(self) -> "Slab":
        t = self.section.thickness_mm
        if t is not None and t < 80:
            self.add_flag("dalle_epaisseur_inferieure_80mm")
        return self


class Footing(IonaElement):
    element_type:     ElementType    = ElementType.FOOTING
    soil_bearing_kpa: Optional[float]= None
    depth_mm:         Optional[float]= None

    @model_validator(mode="after")
    def _check_bearing(self) -> "Footing":
        if self.soil_bearing_kpa is not None and self.soil_bearing_kpa < 50:
            self.add_flag("portance_sol_faible_lt_50kPa")
        return self


class Opening(IonaElement):
    element_type:   ElementType    = ElementType.OPENING
    parent_wall_id: Optional[UUID] = None
    width_mm:       Optional[float]= None
    height_mm:      Optional[float]= None
    sill_height_mm: Optional[float]= None


# ===========================================================================
# ARÊTE DU GRAPHE
# ===========================================================================

class IonaEdge(BaseModel):
    """
    Relation typée entre deux éléments dans le graphe NetworkX.
    weight = charge transmise en kN pour StructuralSupport, sinon 1.0.
    """
    source_id:   UUID
    target_id:   UUID
    edge_type:   EdgeType
    weight:      float                    = 1.0
    description: str                      = ""
    confidence:  float                    = Field(default=1.0, ge=0.0, le=1.0)
    trace:       Optional[TraceabilityLog]= None

    def to_edge_attrs(self) -> Dict[str, Any]:
        return {
            "type":        self.edge_type.value,
            "weight":      self.weight,
            "description": self.description,
            "confidence":  self.confidence,
            "source_file": self.trace.source_file if self.trace else None,
        }


# ===========================================================================
# PROJET COMPLET
# ===========================================================================

class IonaProject(BaseModel):
    """
    Conteneur principal du Digital Twin IONA.
    Agrège tous les éléments, les arêtes et les métadonnées de qualité.
    """
    id:           UUID      = Field(default_factory=uuid4)
    name:         str       = "Projet IONA"
    description:  str       = ""
    created_at:   datetime  = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    source_files: List[str] = Field(default_factory=list)

    walls:    List[Wall]    = Field(default_factory=list)
    columns:  List[Column]  = Field(default_factory=list)
    beams:    List[Beam]    = Field(default_factory=list)
    slabs:    List[Slab]    = Field(default_factory=list)
    footings: List[Footing] = Field(default_factory=list)
    openings: List[Opening] = Field(default_factory=list)
    edges:    List[IonaEdge]= Field(default_factory=list)

    parsing_warnings: List[str] = Field(default_factory=list)
    parsing_errors:   List[str] = Field(default_factory=list)

    model_config = {"arbitrary_types_allowed": True}

    @property
    def all_elements(self) -> List[IonaElement]:
        return (
            self.walls + self.columns + self.beams +
            self.slabs + self.footings + self.openings
        )

    @property
    def mean_confidence(self) -> float:
        elems = self.all_elements
        if not elems:
            return 0.0
        return round(sum(e.confidence for e in elems) / len(elems), 3)

    @property
    def low_confidence_elements(self) -> List[IonaElement]:
        return [e for e in self.all_elements
                if e.confidence_level == ConfidenceLevel.LOW]

    @property
    def flagged_elements(self) -> List[IonaElement]:
        return [e for e in self.all_elements if e.flags]

    def get_by_id(self, uid: UUID) -> Optional[IonaElement]:
        return next((e for e in self.all_elements if e.id == uid), None)

    def add_warning(self, msg: str) -> None:
        self.parsing_warnings.append(msg)

    def add_error(self, msg: str) -> None:
        self.parsing_errors.append(msg)

    def summary(self) -> Dict[str, Any]:
        return {
            "project":         self.name,
            "nb_walls":        len(self.walls),
            "nb_columns":      len(self.columns),
            "nb_beams":        len(self.beams),
            "nb_slabs":        len(self.slabs),
            "nb_footings":     len(self.footings),
            "nb_openings":     len(self.openings),
            "nb_edges":        len(self.edges),
            "mean_confidence": self.mean_confidence,
            "low_conf_count":  len(self.low_confidence_elements),
            "flagged_count":   len(self.flagged_elements),
            "warnings":        len(self.parsing_warnings),
            "errors":          len(self.parsing_errors),
        }


# ===========================================================================
# AUTO-TEST — python models.py
# ===========================================================================
if __name__ == "__main__":
    print("\n=== IUEP models.py v2 — Validation ===\n")

    trace = TraceabilityLog(
        source_file   = "/projets/cotonou_r2.ifc",
        source_format = SourceFormat.IFC,
        source_id     = "3Kl9$abc123",
        source_line   = 142,
        extractor_fn  = "ifc_loader.parse_column",
    )

    col = Column(
        name           = "Poteau P1",
        height_mm      = 3000.0,
        l0_mm          = 3000.0,
        axial_force_kn = 800.0,
        section = SectionProperties(width_mm=300, height_mm=300),
        material = MaterialProperties(
            material_type = MaterialType.REINFORCED_CONCRETE,
            grade         = "C25/30",
            fck_mpa       = 25.0,
            fcd_mpa       = 16.67,
            density_kg_m3 = 2500.0,
        ),
        confidence = 0.92,
        trace      = trace,
    )

    beam = Beam(
        name       = "Poutre P1",
        span_mm    = 5000.0,
        confidence = 0.45,
        section    = SectionProperties(height_mm=400),
        trace      = TraceabilityLog(
            source_file   = "/projets/plan_rdc.dxf",
            source_format = SourceFormat.DXF,
        ),
    )

    projet = IonaProject(name="R+2 Bureau — Cotonou")
    projet.columns.append(col)
    projet.beams.append(beam)
    projet.edges.append(IonaEdge(
        source_id   = col.id,
        target_id   = beam.id,
        edge_type   = EdgeType.STRUCTURAL_SUPPORT,
        weight      = 800.0,
        description = "Poteau P1 → Poutre P1",
    ))

    print("Summary :")
    for k, v in projet.summary().items():
        print(f"  {k:<22} : {v}")

    print(f"\nFlags Colonne : {col.flags}")
    print(f"Flags Poutre  : {beam.flags}")
    print(f"\nConfidence Poutre : {beam.confidence} → {beam.confidence_level.value}")
    print(f"\n✅ models.py v2 OK\n")