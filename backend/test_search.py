"""Step 9 test: build the code index and try some searches."""
import sys
import time

from rich import print

from app import config, scanner, code_parser, code_index

url = sys.argv[1] if len(sys.argv) > 1 else "https://github.com/miguelgrinberg/microblog"
name = scanner.repo_name_from_url(url)
repo_path = config.REPOS_DIR / name

scan = scanner.load_scan(name)
if scan is None:
    scan = scanner.scan_repo(scanner.clone_repo(url))
    scanner.save_scan(scan)
parsed = code_parser.load_parsed(name)
if parsed is None:
    parsed = code_parser.parse_repo(repo_path, scan)
    code_parser.save_parsed(parsed)

start = time.time()
stats = code_index.build_index(repo_path, scan, parsed)
print(f"[green]Index ready in {time.time() - start:.1f}s[/green]\n")

questions = [
    "where are user passwords hashed and checked",
    "how are emails sent",
    "full text search of posts",
    "API authentication with tokens",
]

for q in questions:
    print(f"[bold cyan]Q: {q}[/bold cyan]")
    for h in code_index.search(name, q, k=3):
        print(f"  {h['score']:.3f}  {h['path']}:{h['lines']}  [green]{h['kind']} {h['name']}[/green]")
    print()

# Ask your own questions (press Enter on an empty line to quit)
while True:
    q = input("Ask the code (Enter to quit)> ").strip()
    if not q:
        break
    for h in code_index.search(name, q, k=3):
        print(f"  {h['score']:.3f}  {h['path']}:{h['lines']}  [green]{h['kind']} {h['name']}[/green]")
    print()