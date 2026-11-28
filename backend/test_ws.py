"""Step 16 test: start a run via the API and watch it live over the WebSocket.
Usage:  python test_ws.py [github-url] [limit]
The server must be running in another terminal.
"""
import asyncio
import json
import sys
import urllib.request

import websockets
from rich import print
from rich.markup import escape

API = "http://localhost:8000"
WS = "ws://localhost:8000"

COLORS = {
    "scanner": "cyan", "parser": "cyan", "summarizer": "blue", "indexer": "blue",
    "hierarchy": "magenta", "planner": "yellow", "dispatch": "white",
    "architecture": "green", "api_writer": "green", "readme": "green",
    "verifier": "red", "fixer": "bright_red", "system": "dim",
}


def start_run(url: str, limit: int | None) -> dict:
    body = json.dumps({"url": url, "limit": limit}).encode("utf-8")
    request = urllib.request.Request(f"{API}/api/runs", data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request) as response:
        return json.loads(response.read())


async def watch(run_id: int):
    async with websockets.connect(f"{WS}/ws/runs/{run_id}") as ws:
        async for raw in ws:
            msg = json.loads(raw)
            kind = msg["type"]

            if kind == "log":
                color = COLORS.get(msg["agent"], "white")
                print(f"[{color}]{msg['agent']:>12}[/{color}]  {escape(msg['message'])}")

            elif kind == "status":
                run = msg["run"]
                extra = f" (position {run['queue_position']} in queue)" if run["queue_position"] else ""
                print(f"[bold]>>> status: {run['status']}{extra}[/bold]")

            elif kind == "end":
                run = msg["run"]
                print(f"\n[bold green]Finished:[/bold green] status={run['status']}, "
                      f"score={run['score']}%, llm_calls={run['llm_calls']}, "
                      f"took {run['duration_seconds']}s")
                for round_info in run["verification"].get("history", []):
                    print(f"   verify round {round_info['round']}: {round_info['score']}%")
                if run.get("error"):
                    print(f"[red]{escape(run['error'][-400:])}[/red]")

            elif kind == "error":
                print(f"[red]Error: {msg['message']}[/red]")


url = sys.argv[1] if len(sys.argv) > 1 else "https://github.com/miguelgrinberg/microblog"
limit = int(sys.argv[2]) if len(sys.argv) > 2 else None

run = start_run(url, limit)
print(f"[bold cyan]Started run {run['id']}[/bold cyan] for {url} - connecting to live logs...\n")
asyncio.run(watch(run["id"]))