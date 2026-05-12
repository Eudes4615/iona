"""
modules/rag/indexeur.py — Projet Compagnon
Indexation et recherche documentaire (RAG) via ChromaDB + Ollama.

Enrichissements v2 :
  - Config lue depuis config.yaml v2 (section rag + llm)
  - Gestion d'erreurs granulaire (plus de except: nu)
  - Chunking par caractères (plus fiable que par mots)
  - Déduplication : un même fichier n'est pas réindexé deux fois
  - rechercher() : requête vectorielle avec seuil de similarité
  - supprimer_document() : nettoyage propre de la collection
  - lister_documents() : inventaire de ce qui est indexé
  - Métadonnées enrichies : page, date, taille, hash MD5
  - Cohérence avec logger.py
"""

from __future__ import annotations
import os
import hashlib
import yaml
import logging
from datetime import datetime
from pathlib import Path

import chromadb
import ollama

from utils.logger import log

logger = logging.getLogger("compagnon.rag")

# ---------------------------------------------------------------------------
# Chargement config
# ---------------------------------------------------------------------------
_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "config.yaml"

def _charger_config() -> dict:
    try:
        with open(_CONFIG_PATH, encoding="utf-8") as f:
            cfg = yaml.safe_load(f)
        return cfg
    except FileNotFoundError:
        logger.warning(f"config.yaml introuvable à {_CONFIG_PATH} — valeurs par défaut")
        return {}

_cfg             = _charger_config()
_rag             = _cfg.get("rag", {})
_llm             = _cfg.get("llm", {})
_chemins         = _cfg.get("chemins", {})

CHROMA_PATH      = Path(__file__).resolve().parent.parent.parent / _rag.get("chroma_path", "chroma_db")
CHUNK_SIZE       = _rag.get("chunk_size", 500)          # caractères
CHUNK_OVERLAP    = _rag.get("chunk_overlap", 50)         # caractères
EMBEDDING_MODEL  = _llm.get("embedding_model", "nomic-embed-text")
COLLECTION_NAME  = _rag.get("collection_name", "iona_docs")
TOP_K            = _rag.get("top_k", 3)
SIM_THRESHOLD    = _rag.get("similarity_threshold", 0.7)
EMBED_BATCH_SIZE = _rag.get("embed_batch_size", 32)

# ---------------------------------------------------------------------------
# Client ChromaDB
# ---------------------------------------------------------------------------
_client: chromadb.PersistentClient | None = None

def _get_client() -> chromadb.PersistentClient:
    global _client
    if _client is None:
        CHROMA_PATH.mkdir(parents=True, exist_ok=True)
        _client = chromadb.PersistentClient(path=str(CHROMA_PATH))
    return _client

def get_collection(name: str = COLLECTION_NAME) -> chromadb.Collection:
    return _get_client().get_or_create_collection(
        name=name,
        metadata={"hnsw:space": "cosine"},   # distance cosinus
        embedding_function=None,
    )


# ---------------------------------------------------------------------------
# Embeddings
# ---------------------------------------------------------------------------
def get_embedding(text: str) -> list[float]:
    """Génère un vecteur d'embedding via Ollama."""
    try:
        result = ollama.embed(model=EMBEDDING_MODEL, input=text)
        return result["embeddings"][0]
    except Exception as e:
        logger.error(f"[RAG] Erreur embedding : {e}")
        raise RuntimeError(f"Embedding impossible : {e}") from e

def get_embeddings_batch(textes: list[str]) -> list[list[float]]:
    """Génère les embeddings par batch pour réduire les appels réseau."""
    embeddings = []
    for i in range(0, len(textes), EMBED_BATCH_SIZE):
        batch = textes[i:i + EMBED_BATCH_SIZE]
        try:
            result = ollama.embed(model=EMBEDDING_MODEL, input=batch)
            embeddings.extend(result["embeddings"])
        except Exception as e:
            logger.error(f"[RAG] Erreur batch embedding (batch {i}) : {e}")
            raise RuntimeError(f"Embedding batch impossible : {e}") from e
    return embeddings


# ---------------------------------------------------------------------------
# Chunking (par caractères, plus fiable que par mots)
# ---------------------------------------------------------------------------
def chunk_text(
    text: str,
    size: int = CHUNK_SIZE,
    overlap: int = CHUNK_OVERLAP,
) -> list[str]:
    """
    Découpe un texte en chunks chevauchants.
    Chunking par caractères (plus précis que par mots pour les formules).
    """
    text   = text.strip()
    chunks = []
    start  = 0
    while start < len(text):
        fin   = start + size
        chunk = text[start:fin].strip()
        if chunk:
            chunks.append(chunk)
        start += size - overlap
    return chunks


# ---------------------------------------------------------------------------
# Extraction de texte
# ---------------------------------------------------------------------------
def _extraire_pdf(filepath: Path) -> tuple[list[tuple[str, int]], str | None]:
    """
    Extrait le texte d'un PDF page par page.
    Retourne : liste de (texte_page, numero_page), ou erreur string.
    Tente PyPDF d'abord, puis OCR Tesseract si pages vides.
    """
    pages = []
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(filepath))
        for i, page in enumerate(reader.pages):
            t = page.extract_text() or ""
            pages.append((t.strip(), i + 1))
    except ImportError:
        return [], "pypdf non installé (pip install pypdf)"
    except Exception as e:
        return [], f"Erreur lecture PDF : {e}"

    # Si toutes les pages sont vides → OCR
    if all(not t for t, _ in pages):
        try:
            import pytesseract
            from pdf2image import convert_from_path
            images = convert_from_path(str(filepath))
            pages  = []
            for i, img in enumerate(images):
                t = pytesseract.image_to_string(img, lang="fra+eng")
                pages.append((t.strip(), i + 1))
        except ImportError:
            return [], "PDF scanné mais pytesseract/pdf2image non installés"
        except Exception as e:
            return [], f"OCR échoué : {e}"

    return pages, None


def _extraire_docx(filepath: Path) -> tuple[str, str | None]:
    try:
        from docx import Document
        doc  = Document(str(filepath))
        text = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
        return text, None
    except ImportError:
        return "", "python-docx non installé (pip install python-docx)"
    except Exception as e:
        return "", f"Erreur lecture DOCX : {e}"


def _extraire_txt(filepath: Path) -> tuple[str, str | None]:
    try:
        with open(filepath, encoding="utf-8") as f:
            return f.read(), None
    except Exception as e:
        return "", f"Erreur lecture TXT : {e}"


# ---------------------------------------------------------------------------
# Hash MD5 pour déduplication
# ---------------------------------------------------------------------------
def _md5(filepath: Path) -> str:
    h = hashlib.md5()
    with open(filepath, "rb") as f:
        for bloc in iter(lambda: f.read(8192), b""):
            h.update(bloc)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Indexation
# ---------------------------------------------------------------------------
def indexer_document(filepath: str | Path) -> dict:
    """
    Indexe un document dans ChromaDB.

    Formats supportés : .pdf, .docx, .txt, .md
    Déduplication : si le fichier (MD5) est déjà indexé, retourne sans réindexer.

    Returns:
        dict avec succès, nb_chunks, source, erreur éventuelle.
    """
    filepath = Path(filepath)
    if not filepath.exists():
        return {"succes": False, "erreur": f"Fichier introuvable : {filepath}"}

    ext      = filepath.suffix.lower()
    source   = filepath.name
    hash_md5 = _md5(filepath)
    taille   = filepath.stat().st_size
    date_idx = datetime.now().isoformat()

    # — Déduplication —
    collection = get_collection()
    existants  = collection.get(where={"hash_md5": hash_md5})
    if existants["ids"]:
        msg = f"Document déjà indexé ({len(existants['ids'])} chunks) : {source}"
        logger.info(f"[RAG] {msg}")
        return {"succes": True, "deja_indexe": True, "message": msg, "source": source}

    # — Extraction —
    chunks_avec_meta: list[tuple[str, dict]] = []

    if ext == ".pdf":
        pages, erreur = _extraire_pdf(filepath)
        if erreur:
            return {"succes": False, "erreur": erreur, "source": source}
        for texte_page, num_page in pages:
            for chunk in chunk_text(texte_page):
                chunks_avec_meta.append((chunk, {"page": num_page}))

    elif ext in (".docx", ".doc"):
        texte, erreur = _extraire_docx(filepath)
        if erreur:
            return {"succes": False, "erreur": erreur, "source": source}
        for chunk in chunk_text(texte):
            chunks_avec_meta.append((chunk, {"page": 0}))

    elif ext in (".txt", ".md"):
        texte, erreur = _extraire_txt(filepath)
        if erreur:
            return {"succes": False, "erreur": erreur, "source": source}
        for chunk in chunk_text(texte):
            chunks_avec_meta.append((chunk, {"page": 0}))

    else:
        return {"succes": False, "erreur": f"Format '{ext}' non supporté",
                "formats_ok": [".pdf", ".docx", ".txt", ".md"]}

    if not chunks_avec_meta:
        return {"succes": False, "erreur": "Aucun texte extrait du document", "source": source}

    # — Embeddings par batch —
    textes = [c for c, _ in chunks_avec_meta]
    try:
        embeddings = get_embeddings_batch(textes)
    except RuntimeError as e:
        return {"succes": False, "erreur": str(e), "source": source}

    # — Ajout dans ChromaDB —
    ids       = [f"{hash_md5}_{i}" for i in range(len(textes))]
    metadatas = [
        {
            "source":   source,
            "chunk":    i,
            "page":     meta["page"],
            "hash_md5": hash_md5,
            "taille":   taille,
            "date_idx": date_idx,
        }
        for i, (_, meta) in enumerate(chunks_avec_meta)
    ]

    collection.add(
        embeddings=embeddings,
        documents=textes,
        metadatas=metadatas,
        ids=ids,
    )

    msg = f"{len(textes)} chunks indexés depuis '{source}'"
    log("rag_indexeur", source, output=msg)
    logger.info(f"[RAG] {msg}")

    return {
        "succes":    True,
        "source":    source,
        "nb_chunks": len(textes),
        "hash_md5":  hash_md5,
        "message":   msg,
    }


# ---------------------------------------------------------------------------
# Recherche
# ---------------------------------------------------------------------------
def rechercher(
    requete: str,
    top_k: int = TOP_K,
    seuil: float = SIM_THRESHOLD,
    collection_name: str = COLLECTION_NAME,
) -> list[dict]:
    """
    Recherche les chunks les plus pertinents pour une requête.

    Args:
        requete         : Question ou extrait à rechercher.
        top_k           : Nombre max de résultats.
        seuil           : Score de similarité minimum (0→1, cosinus).
        collection_name : Nom de la collection ChromaDB.

    Returns:
        Liste de dicts : {"texte", "source", "page", "score", "chunk_id"}.
    """
    try:
        embedding  = get_embedding(requete)
    except RuntimeError as e:
        log("rag_recherche", requete, error=str(e))
        return []

    collection = get_collection(collection_name)
    resultats  = collection.query(
        query_embeddings=[embedding],
        n_results=min(top_k, collection.count() or 1),
        include=["documents", "metadatas", "distances"],
    )

    extraits = []
    for doc, meta, dist in zip(
        resultats["documents"][0],
        resultats["metadatas"][0],
        resultats["distances"][0],
    ):
        # Distance cosinus ChromaDB : 0 = identique, 2 = opposé
        # Score similarité = 1 - dist/2
        score = round(1 - dist / 2, 4)
        if score >= seuil:
            extraits.append({
                "texte":    doc,
                "source":   meta.get("source", "?"),
                "page":     meta.get("page", 0),
                "chunk":    meta.get("chunk", 0),
                "score":    score,
                "chunk_id": meta.get("hash_md5", "")[:8],
            })

    log("rag_recherche", requete,
        output=f"{len(extraits)}/{top_k} résultats au-dessus du seuil {seuil}")
    return extraits


# ---------------------------------------------------------------------------
# Gestion de la collection
# ---------------------------------------------------------------------------
def lister_documents(collection_name: str = COLLECTION_NAME) -> list[dict]:
    """Retourne la liste des documents indexés avec leurs métadonnées."""
    collection = get_collection(collection_name)
    tous       = collection.get(include=["metadatas"])
    vus: dict[str, dict] = {}
    for meta in tous["metadatas"]:
        src = meta.get("source", "?")
        if src not in vus:
            vus[src] = {
                "source":   src,
                "hash_md5": meta.get("hash_md5", "?"),
                "date_idx": meta.get("date_idx", "?"),
                "taille":   meta.get("taille", 0),
                "nb_chunks": 0,
            }
        vus[src]["nb_chunks"] += 1
    return list(vus.values())


def supprimer_document(source: str, collection_name: str = COLLECTION_NAME) -> dict:
    """Supprime tous les chunks d'un document de la collection."""
    collection = get_collection(collection_name)
    existants  = collection.get(where={"source": source})
    if not existants["ids"]:
        return {"succes": False, "erreur": f"Document '{source}' non trouvé."}
    collection.delete(ids=existants["ids"])
    msg = f"{len(existants['ids'])} chunks supprimés pour '{source}'"
    log("rag_indexeur", source, output=msg)
    return {"succes": True, "message": msg, "nb_supprimes": len(existants["ids"])}


def stats_collection(collection_name: str = COLLECTION_NAME) -> dict:
    """Retourne les statistiques de la collection."""
    collection = get_collection(collection_name)
    docs       = lister_documents(collection_name)
    return {
        "collection":     collection_name,
        "nb_chunks_total": collection.count(),
        "nb_documents":   len(docs),
        "documents":      docs,
    }


# ---------------------------------------------------------------------------
# Tests rapides
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    print(f"\n=== Stats collection '{COLLECTION_NAME}' ===")
    stats = stats_collection()
    print(f"  Chunks : {stats['nb_chunks_total']}")
    print(f"  Docs   : {stats['nb_documents']}")
    for d in stats["documents"]:
        print(f"    - {d['source']} ({d['nb_chunks']} chunks — {d['date_idx'][:10]})")

    if stats["nb_chunks_total"] > 0:
        print("\n=== Test recherche ===")
        res = rechercher("enrobage minimal classe XC3", top_k=2)
        for r in res:
            print(f"  [{r['score']:.3f}] {r['source']} p.{r['page']} — {r['texte'][:80]}…")