"""
DocSync - central settings for the whole project.
Every other file imports from here instead of reading .env directly,
so changing a model or provider only ever needs one edit.
"""
import os
from pathlib import Path
from dotenv import load_dotenv

APP_NAME = "DocSync"

# backend/ folder (this file is backend/app/config.py, so go up two levels)
BASE_DIR = Path(__file__).resolve().parent.parent

# Load secrets and settings from backend/.env
load_dotenv(BASE_DIR / ".env")

# ---------- LLM provider ----------
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "groq").lower()   # "groq" or "ollama"

# Groq (cloud) - uses an OpenAI-compatible API
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
GROQ_FAST_MODEL = os.getenv("GROQ_FAST_MODEL", "llama-3.1-8b-instant")
GROQ_SMART_MODEL = os.getenv("GROQ_SMART_MODEL", "llama-3.3-70b-versatile")

# Ollama (local) - also exposes an OpenAI-compatible API at /v1
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1")
OLLAMA_FAST_MODEL = os.getenv("OLLAMA_FAST_MODEL", "qwen2.5-coder:3b")
OLLAMA_SMART_MODEL = os.getenv("OLLAMA_SMART_MODEL", "qwen2.5-coder:3b")

# Embeddings always run locally through Ollama (light enough for any laptop)
EMBED_MODEL = os.getenv("EMBED_MODEL", "nomic-embed-text")

# ---------- Folders ----------
DATA_DIR = BASE_DIR / "data"
REPOS_DIR = DATA_DIR / "repos"      # cloned GitHub repos
CACHE_DIR = DATA_DIR / "cache"      # saved LLM results (avoid repeat calls)
OUTPUT_DIR = DATA_DIR / "output"    # generated docs

for folder in (REPOS_DIR, CACHE_DIR, OUTPUT_DIR):
    folder.mkdir(parents=True, exist_ok=True)