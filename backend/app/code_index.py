"""
DocSync - Step 9: semantic code search (RAG).
Splits code into chunks (one per function/class/method), embeds them locally
with Ollama (nomic-embed-text) and stores them in ChromaDB.
Agents can then search the code by meaning: search(repo, "where are passwords hashed?").
Re-indexing only processes files that changed.
"""
import hashlib
import json
import re
from pathlib import Path

import chromadb
from chromadb.config import Settings

from app import config, llm

CHROMA_DIR = config.DATA_DIR / "chroma"
MAX_LINES = 80          # pieces longer than this get split...
WINDOW = 60             # ...into windows of this many lines
EMBED_CHARS = 1500      # characters of code sent to the embedding model per chunk
STORE_CHARS = 2000      # characters of code stored for agents to read
BATCH_SIZE = 16         # chunks embedded per Ollama call

_client = None


# ---------- ChromaDB setup ----------
def get_client():
    global _client
    if _client is None:
        CHROMA_DIR.mkdir(parents=True, exist_ok=True)
        _client = chromadb.PersistentClient(
            path=str(CHROMA_DIR),
            settings=Settings(anonymized_telemetry=False),
        )
    return _client


def collection_name(repo_name: str) -> str:
    """Chroma names must be 3-63 chars of letters, digits, '-' or '_'."""
    safe = re.sub(r"[^a-zA-Z0-9_-]", "-", repo_name).strip("-_")
    if len(safe) > 50:
        safe = safe[:40].strip("-_") + "-" + hashlib.md5(repo_name.encode()).hexdigest()[:8]
    return f"code-{safe}"


def get_collection(repo_name: str):
    return get_client().get_or_create_collection(
        name=collection_name(repo_name),
        embedding_function=None,            # we provide our own embeddings
        metadata={"hnsw:space": "cosine"},  # cosine similarity
    )


# ---------- chunking ----------
def item_starts(info: dict) -> list[tuple]:
    """(line, name, kind) for every function, class and method in a file."""
    starts = set()
    for fn in info.get("functions", []):
        starts.add((fn["line_start"], fn["name"], "function"))
    for cls in info.get("classes", []):
        starts.add((cls["line_start"], cls["name"], "class"))
        for m in cls["methods"]:
            starts.add((m["line_start"], f"{cls['name']}.{m['name']}", "method"))
    return sorted(starts)


def chunk_file(text: str, info: dict) -> list[dict]:
    """Split a file into chunks along function/class boundaries."""
    lines = text.splitlines()
    total = len(lines)
    if total == 0:
        return []

    starts = item_starts(info)
    segments = []

    # Code before the first function/class (imports, setup, module docstring)
    first = starts[0][0] - 1 if starts else total
    if first >= 1:
        segments.append((1, first, "(module top)", "module"))

    # One segment per function/class/method, ending where the next one starts
    for i, (start, name, kind) in enumerate(starts):
        end = starts[i + 1][0] - 1 if i + 1 < len(starts) else total
        segments.append((start, max(start, end), name, kind))

    chunks = []
    for start, end, name, kind in segments:
        if end - start + 1 <= MAX_LINES:
            pieces = [(start, end)]
        else:
            pieces = [(s, min(s + WINDOW - 1, end)) for s in range(start, end + 1, WINDOW)]

        for p_start, p_end in pieces:
            code = "\n".join(lines[p_start - 1:p_end]).strip()
            if len(code) < 20:          # skip near-empty pieces
                continue
            chunks.append({
                "name": name,
                "kind": kind,
                "line_start": p_start,
                "line_end": p_end,
                "code": code,
            })
    return chunks


# ---------- index state (which file versions are indexed) ----------
def state_path(repo_name: str) -> Path:
    folder = config.CACHE_DIR / repo_name
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "index_state.json"


def load_state(repo_name: str) -> dict:
    path = state_path(repo_name)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def save_state(repo_name: str, state: dict):
    state_path(repo_name).write_text(json.dumps(state, indent=2), encoding="utf-8")


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# ---------- building the index ----------
def build_index(repo_path: Path, scan: dict, parsed: dict, on_progress=print) -> dict:
    """Index all code files. Only new/changed files are embedded again."""
    repo_name = scan["repo_name"]
    collection = get_collection(repo_name)
    state = load_state(repo_name)

    # If the database was wiped but the state file wasn't, start fresh
    if state and collection.count() == 0:
        state = {}

    code_files = {f["path"]: f for f in scan["files"] if f["is_code"]}
    stats = {"unchanged": 0, "updated": 0, "removed": 0, "chunks_added": 0}

    # Files deleted from the repo -> remove their chunks
    for path in list(state):
        if path not in code_files:
            collection.delete(where={"path": path})
            del state[path]
            stats["removed"] += 1

    # Find new or changed files and chunk them
    new_chunks = []
    for path, f in code_files.items():
        text = (repo_path / path).read_text(encoding="utf-8", errors="ignore")
        h = text_hash(text)
        if state.get(path) == h:
            stats["unchanged"] += 1
            continue

        if path in state:                       # changed file: drop its old chunks
            collection.delete(where={"path": path})

        info = parsed["files"].get(path, {})
        for i, chunk in enumerate(chunk_file(text, info)):
            chunk.update({"id": f"{path}::{i}", "path": path,
                          "language": f["language"], "file_hash": h})
            new_chunks.append(chunk)
        state[path] = h
        stats["updated"] += 1

    # Embed + store in batches
    on_progress(f"Code index: {stats['updated']} files to embed "
                f"({len(new_chunks)} chunks), {stats['unchanged']} unchanged")

    for b in range(0, len(new_chunks), BATCH_SIZE):
        batch = new_chunks[b:b + BATCH_SIZE]
        texts = [
            f"search_document: File: {c['path']}\n{c['kind']} {c['name']}\n{c['code'][:EMBED_CHARS]}"
            for c in batch
        ]
        vectors = llm.embed(texts)
        collection.add(
            ids=[c["id"] for c in batch],
            embeddings=vectors,
            documents=[c["code"][:STORE_CHARS] for c in batch],
            metadatas=[{
                "path": c["path"], "name": c["name"], "kind": c["kind"],
                "language": c["language"], "line_start": c["line_start"],
                "line_end": c["line_end"], "file_hash": c["file_hash"],
            } for c in batch],
        )
        stats["chunks_added"] += len(batch)
        on_progress(f"  embedded {min(b + BATCH_SIZE, len(new_chunks))}/{len(new_chunks)} chunks")

    save_state(repo_name, state)
    stats["total_chunks"] = collection.count()
    on_progress(f"Code index: done - {stats}")
    return stats


# ---------- searching ----------
def search(repo_name: str, query: str, k: int = 5,
           path: str | None = None, kind: str | None = None) -> list[dict]:
    """Find the k code chunks most related to the query (optionally filtered)."""
    collection = get_collection(repo_name)
    if collection.count() == 0:
        return []

    filters = []
    if path:
        filters.append({"path": path})
    if kind:
        filters.append({"kind": kind})
    where = None
    if len(filters) == 1:
        where = filters[0]
    elif len(filters) > 1:
        where = {"$and": filters}

    query_vector = llm.embed(f"search_query: {query}")[0]
    result = collection.query(
        query_embeddings=[query_vector],
        n_results=min(k, collection.count()),
        where=where,
    )

    hits = []
    for doc, meta, distance in zip(result["documents"][0], result["metadatas"][0],
                                   result["distances"][0]):
        hits.append({
            "path": meta["path"],
            "name": meta["name"],
            "kind": meta["kind"],
            "lines": f"{meta['line_start']}-{meta['line_end']}",
            "score": round(1 - distance, 3),     # cosine similarity: higher = closer
            "code": doc,
        })
    return hits


def format_hits(hits: list[dict], max_code_chars: int = 800) -> str:
    """Search results as plain text, ready to paste into an agent's prompt."""
    blocks = []
    for h in hits:
        blocks.append(
            f"[{h['path']} lines {h['lines']} | {h['kind']} {h['name']} | score {h['score']}]\n"
            f"{h['code'][:max_code_chars]}"
        )
    return "\n\n".join(blocks) or "(no results)"