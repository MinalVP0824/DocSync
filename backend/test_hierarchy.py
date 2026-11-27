"""Step 7 test: build module summaries and the project overview."""
import sys
import time

from rich import print
from rich.table import Table

from app import config, scanner, code_parser, summarizer, hierarchy, llm

url = sys.argv[1] if len(sys.argv) > 1 else "https://github.com/miguelgrinberg/microblog"
name = scanner.repo_name_from_url(url)
repo_path = config.REPOS_DIR / name

# Reuse earlier steps' output, or create it now
scan = scanner.load_scan(name)
if scan is None:
    scan = scanner.scan_repo(scanner.clone_repo(url))
    scanner.save_scan(scan)
parsed = code_parser.load_parsed(name)
if parsed is None:
    parsed = code_parser.parse_repo(repo_path, scan)
    code_parser.save_parsed(parsed)
summaries = summarizer.load_summaries(name)
if summaries is None:
    summaries = summarizer.summarize_repo(repo_path, scan, parsed)

start = time.time()
result = hierarchy.build_hierarchy(repo_path, scan, parsed, summaries)

# Modules table
table = Table(title="Modules", show_lines=True)
table.add_column("Module", style="cyan")
table.add_column("Name", style="magenta")
table.add_column("Purpose")
table.add_column("Uses")
for module, info in result["modules"].items():
    table.add_row(module, info["name"], info["purpose"],
                  ", ".join(result["module_graph"].get(module, [])))
print(table)

# Project overview
o = result["overview"]
print(f"\n[bold cyan]{o['project_name']}[/bold cyan] ({o['project_type']})")
print(f"[italic]{o['one_liner']}[/italic]\n")
print(o["description"])

print("\n[bold]Main features:[/bold]")
for f in o["main_features"]:
    print(f"  - {f}")

print(f"\n[bold]Tech stack:[/bold] {', '.join(o['tech_stack'])}")

print("\n[bold]Architecture:[/bold]")
print(o["architecture_overview"])

print("\n[bold]How it works:[/bold]")
for n, step in enumerate(o["how_it_works"], start=1):
    print(f"  {n}. {step}")

print("\n[bold]Setup hints:[/bold]")
for h in o["setup_hints"]:
    print(f"  - {h}")

print(f"\nTime: {time.time() - start:.1f}s | LLM stats: {llm.stats}")