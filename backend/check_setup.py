"""Run this to confirm the DocSync setup is correct."""
from rich import print
from app import config

print(f"[bold cyan]{config.APP_NAME} setup check[/bold cyan]\n")

print(f"Provider:      {config.LLM_PROVIDER}")

key = config.GROQ_API_KEY
if key and key != "paste_your_key_here":
    print(f"Groq key:      [green]found[/green] ({key[:4]}...{key[-4:]})")
else:
    print("Groq key:      [red]MISSING - add it to backend/.env[/red]")

print(f"Groq models:   fast={config.GROQ_FAST_MODEL}, smart={config.GROQ_SMART_MODEL}")
print(f"Ollama models: fast={config.OLLAMA_FAST_MODEL}, smart={config.OLLAMA_SMART_MODEL}")
print(f"Embed model:   {config.EMBED_MODEL}")
print(f"Data folder:   {config.DATA_DIR}")

for name in ("repos", "cache", "output"):
    exists = (config.DATA_DIR / name).exists()
    status = "[green]ok[/green]" if exists else "[red]missing[/red]"
    print(f"  data/{name}: {status}")