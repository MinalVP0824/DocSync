"""Step 3 test: checks that Groq and Ollama both work through llm.py."""
import time

from rich import print

from app import config, llm


def section(title: str):
    print(f"\n[bold cyan]== {title} ==[/bold cyan]")


# 1. Which Groq models exist right now?
section("1. Groq models available")
try:
    models = llm.list_models("groq")
    for name in models:
        print("  ", name)
    for name in (config.GROQ_FAST_MODEL, config.GROQ_SMART_MODEL):
        if name in models:
            print(f"Configured model {name}: [green]available[/green]")
        else:
            print(f"Configured model {name}: [red]NOT available - pick one from the list above[/red]")
except Exception as e:
    print(f"[red]Groq error:[/red] {e}")

# 2. Groq chat, both tiers
section("2. Groq chat (fast + smart)")
for tier in ("fast", "smart"):
    try:
        start = time.time()
        reply = llm.chat("In one sentence, what is a README file for?", tier=tier, provider="groq")
        print(f"[green]{tier}[/green] ({time.time() - start:.1f}s): {reply}")
    except Exception as e:
        print(f"[red]{tier} failed:[/red] {e}")

# 3. Ollama chat (local)
section("3. Ollama chat (local)")
try:
    start = time.time()
    reply = llm.chat("In one sentence, what is a README file for?", provider="ollama")
    print(f"[green]ollama[/green] ({time.time() - start:.1f}s): {reply}")
except Exception as e:
    print(f"[red]Ollama failed:[/red] {e}")

# 4. JSON mode - agents will use this to pass structured data
section("4. JSON mode")
try:
    data = llm.chat_json(
        'Describe this Python function as JSON with keys "name", "purpose", '
        '"parameters" (list of strings): def add(a, b): return a + b',
        provider="groq",
    )
    print(data)
    print(f"Type: {type(data).__name__}, purpose = {data.get('purpose')}")
except Exception as e:
    print(f"[red]JSON test failed:[/red] {e}")

# 5. Embeddings (local)
section("5. Embeddings")
try:
    vectors = llm.embed(["def add(a, b): return a + b", "hello world"])
    print(f"Got {len(vectors)} vectors, each with {len(vectors[0])} numbers")
except Exception as e:
    print(f"[red]Embedding failed:[/red] {e}")

section("Stats")
print(llm.stats)