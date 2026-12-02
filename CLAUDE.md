# CLAUDE.md

Guidance for Claude Code when working in this repository.

## What this is

An AWS SAM app that has Claude write SEO blog posts, scores them with a deterministic checker, and publishes
approved posts to Sanity. Site-specific configuration lives in `src/site.json` (template:
`src/site.example.json`). Secrets live in one Secrets Manager secret (`sanity-blogger/credentials`).

## Commands

- `make test`: pytest. Fully offline, using moto DynamoDB and a fake Claude client (`tests/conftest.py`).
- `make lint`: ruff and cfn-lint.
- `sam build && sam deploy --guided`: deploy.
- `cd src && python -m sanity_blogger.cli run --dry-run`: generate locally without publishing.

## Architecture

`handlers.workflow_handler` → `pipeline.Pipeline.run`. The pipeline runs `agents/topics` → `agents/research`
→ `agents/writer` → `images` → `agents/checker`, with a revision loop that feeds checker fixes back into
`writer.revise`, then delivers (email review, auto-publish or Sanity draft). `handlers.approval_handler` serves
`GET /review` (preview) and `POST /review` (approve or decline).

## Rules

- Every Claude call goes through `LLM.structured()`: structured output (`output_config.format`) with a JSON
  schema, plus streaming. Don't send `temperature`. Current models reject it.
- The writer outputs Markdown. `portable_text.py` converts it to Portable Text. Don't ask the model for
  Portable Text JSON.
- Keep the checker free of LLM calls.
- Write to DynamoDB through `WorkflowStore`, which converts floats to `Decimal`. Use the status GSI rather than
  scans.
- No site- or brand-specific strings in code. Add a `site.json` option, with a default in
  `config.DEFAULT_SITE`, instead.
