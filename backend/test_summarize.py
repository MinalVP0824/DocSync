"""Step 6 test: summarise the most important files of a repo."""
import argparse
import time

from rich import print
from rich.table import Table

from app import config, scanner, code_parser, summarizer, llm

ap = argparse.ArgumentParser()
ap.add_argument("url", nargs="?", default="https://github.com/miguelgrinberg/microblog")
ap.add_argument("--limit", type=int, default=5, help="how many files (default 5)")
ap.add_argument("--all", action="store_true", help="summarise every code file")
args = ap.parse_args()

name = scanner.repo_name_from_url(args.url)
repo_path = config.REPOS_DIR / name

# Reuse earlier steps' output, or create it now
scan = scanner.load_scan(name)
if scan is None:
    scan = scanner.scan_repo(scanner.clone_repo(args.url))
    scanner.save_scan(scan)
parsed = code_parser.load_parsed(name)
if parsed is None:
    parsed = code_parser.parse_repo(repo_path, scan)
    code_parser.save_parsed(parsed)

start = time.time()
summaries = summarizer.summarize_repo(
    repo_path, scan, parsed, limit=None if args.all else args.limit
)

table = Table(title=f"File summaries - {name}", show_lines=True)
table.add_column("File", style="cyan")
table.add_column("Role", style="magenta")
table.add_column("Purpose")
for path, s in summaries.items():
    table.add_row(path, s["role"], s.get("error") or s["purpose"])
print(table)

# Show one summary in full
first_path, first = next(iter(summaries.items()))
print(f"\n[bold]Full summary of {first_path}:[/bold]")
print(first)

print(f"\nTime: {time.time() - start:.1f}s | LLM stats: {llm.stats}")