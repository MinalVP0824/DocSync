"""Step 5 test: parse a repo and show the extracted facts."""
import sys

from rich import print
from rich.table import Table

from app import config, scanner, code_parser

url = sys.argv[1] if len(sys.argv) > 1 else "https://github.com/pallets/itsdangerous"
name = scanner.repo_name_from_url(url)

# Reuse the scan from Step 4 if it exists, otherwise clone + scan now
scan = scanner.load_scan(name)
if scan is None:
    print("[yellow]No saved scan - cloning and scanning first...[/yellow]")
    scan = scanner.scan_repo(scanner.clone_repo(url))
    scanner.save_scan(scan)

parsed = code_parser.parse_repo(config.REPOS_DIR / name, scan)
saved_to = code_parser.save_parsed(parsed)

print(f"\n[bold cyan]Parsed {parsed['repo_name']}[/bold cyan]")
print(parsed["totals"])

print(f"\n[bold]External packages:[/bold] {', '.join(parsed['external_packages']) or 'none'}")

print("\n[bold]Most imported files (core modules):[/bold]")
for path, count in parsed["most_imported"][:5]:
    print(f"  {path}  <- imported by {count} files")

if parsed["routes"]:
    table = Table(title="API routes found")
    table.add_column("Method")
    table.add_column("Path")
    table.add_column("Handler")
    table.add_column("File")
    for r in parsed["routes"][:15]:
        table.add_row(r["method"], r["path"], r["function"], r["file"])
    print(table)
else:
    print("\n[bold]API routes:[/bold] none (normal for libraries)")

# Show one example file: the one with the most functions + methods
def item_count(info):
    return len(info["functions"]) + sum(len(c["methods"]) for c in info["classes"])

example_path, example = max(parsed["files"].items(), key=lambda kv: item_count(kv[1]))
print(f"\n[bold]Example file:[/bold] {example_path} ({example['parse_method']})")
if example["docstring"]:
    print(f"  Docstring: {example['docstring']}")
print(f"  Imports from repo: {example['imports_internal']}")
for fn in example["functions"][:5]:
    print(f"  [green]{fn['signature']}[/green]")
    if fn["docstring"]:
        print(f"      {fn['docstring'][:100]}")
for cls in example["classes"][:3]:
    print(f"  [magenta]class {cls['name']}[/magenta]({', '.join(cls['bases'])}) "
          f"- {len(cls['methods'])} methods")
    for m in cls["methods"][:4]:
        print(f"      [green]{m['signature']}[/green]")

print(f"\n[green]Saved to:[/green] {saved_to}")