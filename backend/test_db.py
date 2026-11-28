"""Step 14 test: run DocSync through the service layer and inspect the database."""
import sys

from rich import print
from rich.table import Table

from app import db, service

url = sys.argv[1] if len(sys.argv) > 1 else "https://github.com/miguelgrinberg/microblog"

print(f"[bold cyan]Running DocSync for {url} (logs go to the database)...[/bold cyan]")
run_id = service.generate_docs(url, echo=False)

run = db.get_run(run_id)
duration = (run.finished_at - run.started_at).total_seconds() if run.finished_at else 0
print(f"\n[bold]Run {run.id}[/bold]: status=[green]{run.status}[/green], score={run.score}%, "
      f"llm_calls={run.llm_calls}, commit={run.commit[:7]}, took {duration:.1f}s")
if run.error:
    print(f"[red]Error:[/red] {run.error[-500:]}")

logs = db.get_logs(run_id)
print(f"\n[bold]{len(logs)} log lines stored.[/bold] Last 6:")
for line in logs[-6:]:
    print(f"  #{line.id}  {line.message}")

docs = db.latest_docs(run.repo_id)
table = Table(title="Latest document versions")
table.add_column("Document")
table.add_column("Version id")
table.add_column("From run")
table.add_column("Size")
for doc_type, doc in docs.items():
    table.add_row(doc_type, str(doc.id), str(doc.run_id), f"{len(doc.content):,} chars")
print(table)

runs = db.list_runs(run.repo_id)
table = Table(title="Run history for this repo")
table.add_column("Run")
table.add_column("Status")
table.add_column("Score")
table.add_column("LLM calls")
table.add_column("Commit")
for r in runs:
    table.add_row(str(r.id), r.status, f"{r.score}%" if r.score is not None else "-",
                  str(r.llm_calls), r.commit[:7])
print(table)