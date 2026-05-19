"""
iona/bim/loaders/base_loader.py — IONA IUEP
===========================================
Classe de base abstraite pour tous les loaders de formats.

Principe SOLID — Open/Closed :
  - BaseLoader définit le contrat public (parse, validate, report)
  - Chaque format implémente ce contrat sans modifier la base
  - Ajouter un loader "Revit" = créer RevitLoader(BaseLoader)

Convention de confiance :
  Source IFC  → confidence 0.90 (schéma formel, GUIDs stables)
  Source DXF  → confidence 0.70 (calques nommés, géométrie implicite)
  Source PDF  → confidence 0.40 (extraction visuelle, données fragiles)
  Source JSON → confidence 0.80 (données structurées mais non vérifiées)
"""

from __future__ import annotations

import abc
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from iona.core.models import (
    IonaProject,
    IonaElement,
    SourceFormat,
    TraceabilityLog,
)

logger = logging.getLogger("iona.loaders")


# ===========================================================================
# RÉSULTAT DE PARSING
# ===========================================================================

class ParseResult:
    """
    Encapsule le résultat d'un parsing : projet + métriques + erreurs.
    Permet de chaîner les loaders sans interrompre le pipeline.
    """

    def __init__(self, source_file: str, source_format: SourceFormat):
        self.source_file:   str          = source_file
        self.source_format: SourceFormat = source_format
        self.project:       Optional[IonaProject] = None
        self.errors:        List[str]    = []
        self.warnings:      List[str]    = []
        self.elapsed_s:     float        = 0.0
        self.nb_parsed:     int          = 0
        self.nb_skipped:    int          = 0

    @property
    def success(self) -> bool:
        return self.project is not None and not self.errors

    def add_error(self, msg: str) -> None:
        logger.error(f"[{self.source_format.value}] {msg}")
        self.errors.append(msg)

    def add_warning(self, msg: str) -> None:
        logger.warning(f"[{self.source_format.value}] {msg}")
        self.warnings.append(msg)

    def summary(self) -> Dict[str, Any]:
        s = self.project.summary() if self.project else {}
        return {
            "source":    self.source_file,
            "format":    self.source_format.value,
            "success":   self.success,
            "elapsed_s": round(self.elapsed_s, 3),
            "nb_parsed": self.nb_parsed,
            "nb_skipped":self.nb_skipped,
            "errors":    len(self.errors),
            "warnings":  len(self.warnings),
            **s,
        }

    def __repr__(self) -> str:
        ok = "✅" if self.success else "❌"
        return (
            f"{ok} ParseResult({self.source_format.value} | "
            f"{self.nb_parsed} éléments | "
            f"{len(self.errors)} erreurs | "
            f"{self.elapsed_s:.2f}s)"
        )


# ===========================================================================
# BASE LOADER ABSTRAITE
# ===========================================================================

class BaseLoader(abc.ABC):
    """
    Contrat abstrait pour tous les loaders de formats BIM/CAO.

    Méthodes à implémenter obligatoirement :
      _check_file(path)   → valide le fichier avant parsing
      _parse(path)        → extrait les éléments et construit IonaProject
      _validate(project)  → vérifications post-parsing (cohérence)

    Méthodes fournies (ne pas surcharger) :
      load(path)          → orchestrateur public (chrono + gestion erreur)
      make_trace(...)     → fabrique un TraceabilityLog normalisé
      _warn_missing(...)  → log une propriété manquante
    """

    # Confiance par défaut selon le format (à surcharger si nécessaire)
    DEFAULT_CONFIDENCE: float = 0.5
    SOURCE_FORMAT:      SourceFormat = SourceFormat.MANUAL

    def __init__(self, unit_source: str = "m", strict: bool = False):
        """
        Args:
            unit_source : unité du fichier source ("m", "mm", "cm", "ft").
                          Les longueurs seront converties en mm.
            strict      : si True, lève une exception à la première erreur.
        """
        self.unit_source = unit_source.lower()
        self.strict      = strict
        self._result:  Optional[ParseResult] = None

    # ------------------------------------------------------------------
    # API PUBLIQUE
    # ------------------------------------------------------------------

    def load(self, path: str | Path) -> ParseResult:
        """
        Point d'entrée unique — orchestre le parsing complet.

        Ordre d'exécution :
          1. Vérification du fichier (existence, extension)
          2. Parsing principal → IonaProject
          3. Validation post-parsing
          4. Rapport final

        Returns:
            ParseResult avec project, métriques et erreurs.
        """
        path = Path(path)
        result = ParseResult(str(path), self.SOURCE_FORMAT)
        self._result = result
        t0 = time.perf_counter()

        try:
            # Étape 1 — vérification fichier
            self._check_file(path, result)
            if result.errors and self.strict:
                raise RuntimeError(f"Fichier invalide : {result.errors[-1]}")

            if not result.errors:
                # Étape 2 — parsing
                project = self._parse(path, result)
                if project is None:
                    result.add_error("_parse() a retourné None")
                else:
                    result.project = project
                    # Étape 3 — validation
                    self._validate(project, result)

        except Exception as exc:
            result.add_error(f"Exception non gérée : {type(exc).__name__} — {exc}")
            logger.exception(f"Erreur parsing {path}")

        finally:
            result.elapsed_s = time.perf_counter() - t0

        logger.info(result)
        return result

    # ------------------------------------------------------------------
    # MÉTHODES ABSTRAITES — à implémenter dans chaque sous-classe
    # ------------------------------------------------------------------

    @abc.abstractmethod
    def _check_file(self, path: Path, result: ParseResult) -> None:
        """
        Valide le fichier avant tout parsing.
        Doit ajouter une erreur dans result si le fichier est invalide.
        """

    @abc.abstractmethod
    def _parse(self, path: Path, result: ParseResult) -> Optional[IonaProject]:
        """
        Extrait les éléments et construit l'IonaProject.
        Incrémente result.nb_parsed et result.nb_skipped.
        """

    @abc.abstractmethod
    def _validate(self, project: IonaProject, result: ParseResult) -> None:
        """
        Vérifications de cohérence post-parsing.
        Ex : chaîne de charge continue, sections minimales EC2.
        """

    # ------------------------------------------------------------------
    # HELPERS FOURNIS
    # ------------------------------------------------------------------

    def make_trace(
        self,
        path: Path,
        source_id:    Optional[str] = None,
        source_line:  Optional[int] = None,
        extractor_fn: Optional[str] = None,
    ) -> TraceabilityLog:
        """Fabrique un TraceabilityLog normalisé."""
        return TraceabilityLog(
            source_file   = str(path),
            source_format = self.SOURCE_FORMAT,
            source_id     = source_id,
            source_line   = source_line,
            extractor_fn  = extractor_fn or self.__class__.__name__,
        )

    def _warn_missing(
        self,
        element_name: str,
        property_name: str,
        result: ParseResult,
    ) -> None:
        result.add_warning(
            f"[{element_name}] propriété manquante : {property_name}"
        )

    def _to_mm(self, value: float) -> float:
        """Convertit une longueur de l'unité source vers mm."""
        from iona.core.models import UNIT_TO_MM
        return value * UNIT_TO_MM.get(self.unit_source, 1.0)

    # ------------------------------------------------------------------
    # REPRÉSENTATION
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        return (
            f"{self.__class__.__name__}("
            f"format={self.SOURCE_FORMAT.value}, "
            f"unit_source={self.unit_source}, "
            f"strict={self.strict})"
        )