"""
DocSync - Step 14: service layer (+ Step 19b: stopping runs).
ONE function that both the terminal and the web app use:
run the agent graph for a repo AND record everything in the database
(run status, every log line, the plan, the verification score, document versions).
"""
import json
import traceback

from app import cancellation, db, llm, orchestrator, scanner


def generate_docs(url: str, limit: int | None = None, trigger: str = "manual",
                  run_id: int | None = None, echo: bool = True) -> int:
    """Run DocSync for a repo URL. Returns the run id. Never raises for pipeline errors -
    a failed run is recorded with status 'failed' and its error message,
    a stopped run with status 'cancelled'."""
    db.init_db()
    user = db.get_or_create_user()
    repo = db.get_or_create_repo(url, scanner.repo_name_from_url(url), owner_id=user.id)

    if run_id is None:                       # the web app creates the run first (Step 16)
        run_id = db.create_run(repo.id, trigger=trigger).id
    db.update_run(run_id, status="running", started_at=db.now())

    checking = True                          # while True, every log line checks for Stop

    def record(message: str):
        db.add_log(run_id, message)          # every agent message goes to the database
        if echo:
            print(message)
        if checking:
            cancellation.check(run_id)       # Stop pressed? -> raises RunCancelled

    orchestrator.set_progress_hook(record)
    calls_before = llm.stats["calls"]

    try:
        cancellation.check(run_id)           # stopped before it even started
        state = orchestrator.run(url, limit=limit)
        checking = False                     # pipeline finished - too late to stop, save results
        commit = state["scan"]["commit"]

        changed = db.save_doc_versions(repo.id, run_id, commit, state["docs"])
        record("Saved new document versions: " + (", ".join(changed) if changed
                                                  else "none (no changes since last run)"))

        verification = state.get("verification", {})
        db.update_run(
            run_id,
            status="done",
            finished_at=db.now(),
            commit=commit,
            score=verification.get("score"),
            llm_calls=llm.stats["calls"] - calls_before,
            plan_json=json.dumps(state.get("plan", {})),
            verification_json=json.dumps({
                "latest": verification,
                "history": state.get("verify_history", []),
            }),
        )
        db.update_repo(repo.id, last_commit=commit, updated_at=db.now())
        record(f"Run {run_id} finished - score {verification.get('score')}%")

    except cancellation.RunCancelled:
        checking = False
        record(f"Run {run_id} stopped by user - documents from earlier runs are unchanged")
        db.update_run(
            run_id,
            status="cancelled",
            finished_at=db.now(),
            llm_calls=llm.stats["calls"] - calls_before,
        )

    except Exception as e:
        checking = False                     # so this message can't raise RunCancelled again
        record(f"Run {run_id} FAILED: {str(e)[:200]}")
        db.update_run(
            run_id,
            status="failed",
            finished_at=db.now(),
            error=traceback.format_exc()[-3000:],
            llm_calls=llm.stats["calls"] - calls_before,
        )

    finally:
        cancellation.clear(run_id)
        orchestrator.set_progress_hook(print)   # back to normal printing

    return run_id