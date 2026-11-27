"""
DocSync - Milestone 1: generate a README for any GitHub repo with one command.
Usage:  python run_docsync.py <github-url> [--limit N]
"""
import argparse
import time

from rich import print

from app import scanner, code_parser, summarizer, hierarchy, readme_writer, llm


def main():
    ap = argparse.ArgumentParser(description="Generate documentation for a GitHub repo")
    ap.add_argument("url", help="GitHub repo URL")
    ap.add_argument("--limit", type=int, default=None,
                    help="only summarise the N most important files (faster for testing)")
    args = ap.parse_args()
    start = time.time()

    print("\n[bold cyan]1/5 Cloning & scanning[/bold cyan]")
    repo_path = scanner.clone_repo(args.url)
    scan = scanner.scan_repo(repo_path)
    scanner.save_scan(scan)
    print(f"   {scan['code_files']} code files, main language: {scan['main_language']}")

    print("\n[bold cyan]2/5 Parsing code[/bold cyan]")
    parsed = code_parser.parse_repo(repo_path, scan)
    code_parser.save_parsed(parsed)
    print(f"   {parsed['totals']}")

    print("\n[bold cyan]3/5 Summarising files[/bold cyan]")
    summaries = summarizer.summarize_repo(repo_path, scan, parsed, limit=args.limit)

    print("\n[bold cyan]4/5 Building module + project summaries[/bold cyan]")
    hier = hierarchy.build_hierarchy(repo_path, scan, parsed, summaries)

    print("\n[bold cyan]5/5 Writing README[/bold cyan]")
    result = readme_writer.write_readme(repo_path, scan, parsed, hier)

    print(f"\n[bold green]Done![/bold green] README saved to:\n   {result['path']}")
    print(f"Time: {time.time() - start:.1f}s | LLM stats: {llm.stats}")


if __name__ == "__main__":
    main()