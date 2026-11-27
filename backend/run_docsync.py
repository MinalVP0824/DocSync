"""
DocSync - run the full agent graph for a GitHub repo.
Usage:  python run_docsync.py <github-url> [--limit N]
"""
import argparse
import time

from rich import print
from rich.table import Table

from app import orchestrator, llm


def main():
    ap = argparse.ArgumentParser(description="Generate documentation for a GitHub repo")
    ap.add_argument("url", help="GitHub repo URL")
    ap.add_argument("--limit", type=int, default=None,
                    help="only summarise the N most important files (faster for testing)")
    args = ap.parse_args()
    start = time.time()

    print(f"\n[bold cyan]DocSync[/bold cyan] - {args.url}\n")
    state = orchestrator.run(args.url, limit=args.limit)

    # The planner's decisions
    plan = state["plan"]
    table = Table(title="Documentation plan", show_lines=True)
    table.add_column("Document", style="cyan")
    table.add_column("Include")
    table.add_column("Priority")
    table.add_column("Decided by", style="magenta")
    table.add_column("Reason")
    table.add_column("Focus")
    for d in plan["docs"]:
        table.add_row(d["type"], "[green]yes[/green]" if d["include"] else "[red]no[/red]",
                      str(d["priority"]), d["decided_by"], d["reason"], d["focus"])
    print(table)
    print(f"[bold]Strategy:[/bold] {plan['strategy']}")
    print(f"[bold]Order:[/bold] {' -> '.join(plan['queue'])}")

    # What got produced
    print("\n[bold]Documents:[/bold]")
    for doc_type, info in state["docs"].items():
        print(f"  {doc_type}: {info['status']}  {info['path'] or ''}")

    if state["errors"]:
        print("\n[yellow]Warnings:[/yellow]")
        for e in state["errors"]:
            print(f"  - {e}")

    diagram = orchestrator.save_graph_diagram()
    print(f"\nAgent graph diagram saved to: {diagram}")
    print(f"Time: {time.time() - start:.1f}s | LLM stats: {llm.stats}")


if __name__ == "__main__":
    main()