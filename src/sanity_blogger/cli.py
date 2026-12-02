"""Command line for local runs and operations.

    python -m sanity_blogger.cli check-config
    python -m sanity_blogger.cli run [--topic "Title"] [--dry-run]
    python -m sanity_blogger.cli publish <workflow_id> [--draft]
    python -m sanity_blogger.cli show <workflow_id>
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import replace

from .config import Settings, load_site


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sanity-blogger")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check-config", help="validate site.json and print the effective config")

    run = sub.add_parser("run", help="generate an article now")
    run.add_argument("--topic", help="topic title to write about (defaults to the next topic)")
    run.add_argument("--dry-run", action="store_true", help="skip email and publishing; print the article")

    pub = sub.add_parser("publish", help="publish an article that is awaiting approval")
    pub.add_argument("workflow_id")
    pub.add_argument("--draft", action="store_true", help="create a Sanity draft instead of publishing")

    show = sub.add_parser("show", help="print a stored workflow as JSON")
    show.add_argument("workflow_id")

    args = parser.parse_args(argv)
    settings = Settings.from_env()
    site = load_site(settings.site_config_path)

    if args.cmd == "check-config":
        print(json.dumps({"settings": settings.__dict__, "site": site}, indent=2, default=str))
        print("\nConfig OK", file=sys.stderr)
        return 0

    from .credentials import Credentials
    from .store import WorkflowStore

    store = WorkflowStore(settings.table_name, settings.aws_region, settings.workflow_ttl_days)

    if args.cmd == "run":
        from .pipeline import Pipeline

        if args.dry_run:
            settings = replace(settings, dry_run=True)
        result = Pipeline(settings, site, store=store).run(trigger="cli", topic=args.topic)
        article = result.pop("article", None)
        validation = result.pop("validation", None)
        print(json.dumps(result, indent=2, default=str))
        if article and os.environ.get("PRINT_ARTICLE", "1") != "0":
            print(f"\n# {article['title']}\n\n{article['body_markdown']}")
            print("\n--- quality checks ---")
            print(json.dumps(validation, indent=2, default=str))
        return 0

    workflow = store.get(args.workflow_id)
    if not workflow:
        print(f"No workflow {args.workflow_id}", file=sys.stderr)
        return 1

    if args.cmd == "show":
        print(json.dumps(workflow, indent=2, default=str))
        return 0

    if args.cmd == "publish":
        from .pipeline import publish_workflow
        from .sanity import SanityPublisher

        if not workflow.get("article"):
            print("Workflow has no article to publish", file=sys.stderr)
            return 1
        publisher = SanityPublisher(site, Credentials(settings.credentials_secret, settings.aws_region))
        result = publish_workflow(store, publisher, workflow, as_draft=True if args.draft else None)
        print(json.dumps(result, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
