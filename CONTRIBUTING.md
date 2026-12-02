# Contributing

Thanks for helping out! Bug reports, docs fixes and features are all welcome. Please follow the
[code of conduct](CODE_OF_CONDUCT.md).

1. Fork and create a branch.
2. `pip install -r requirements-dev.txt`
3. Make your change with tests. The suite uses `moto` and a fake Claude client, so it needs no AWS account or API key.
4. `make test lint`
5. Open a pull request describing the change and why.

Guidelines:

- Keep site-specific details out of the code. Anything a user might want to change belongs in `site.json`
  (and in `DEFAULT_SITE` in `config.py`).
- The content checker must stay deterministic and free to run.
- Never log secrets or full tokens.
- New Sanity fields should be added to the field mapping, not hard-coded.
