"""Step 4 test: clone a repo and print its map."""
import sys

from rich import print
from rich.table import Table

from app import scanner

url = sys.argv[1] if len(sys.argv) > 1 else "https://github.com/pallets/itsdangerous"

repo_path = scanner.clone_repo(url)
scan = scanner.scan_repo(repo_path)
saved_to = scanner.save_scan(scan)

print(f"\n[bold cyan]Repo:[/bold cyan] {scan['repo_name']}")
print(f"Latest commit: {scan['commit'][:8]} - {scan['commit_message']}")
print(f"Files: {scan['total_files']} ({scan['code_files']} code), "
      f"{scan['total_code_lines']} lines of code")
print(f"Main language: [green]{scan['main_language']}[/green]")

table = Table(title="Languages (by lines of code)")
table.add_column("Language")
table.add_column("Lines", justify="right")
for lang, lines in scan["languages"].items():
    table.add_row(lang, str(lines))
print(table)

print("\n[bold]Special files:[/bold]")
for kind, paths in scan["special_files"].items():
    print(f"  {kind}: {', '.join(paths)}")

print(f"\n[bold]Entry points:[/bold] {scan['entry_points'] or 'none found'}")

print("\n[bold]Top folders:[/bold]")
for folder, count in list(scan["folders"].items())[:8]:
    print(f"  {folder}: {count} files")

print(f"\n[bold]Skipped:[/bold] {scan['skipped']}")
print(f"\n[green]Saved scan to:[/green] {saved_to}")