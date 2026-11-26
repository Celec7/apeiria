# Model catalog maintenance

The installed application reads the generated offline catalog and does not need
Node.js. To regenerate it, provide exact input snapshots:

1. Download the models.dev v2 catalog from the URL in `versions.json`.
2. At the pinned Pi checkout, confirm `git rev-parse HEAD` matches `pi_revision`.
3. Generate Pi's machine-readable public catalog with its `catalog/generate.ts`
   command and `--json-only --json-output <directory>`.
4. Run `uv run python -m tools.models.generate_catalog` with the two snapshot
   paths and the full Pi revision.

The generator validates both snapshots, writes sorted, two-space-indented JSON
atomically, and does not update supplier configuration or selected models.
Review the generated diff before committing it. Snapshot URLs or data are not
re-fetched implicitly by the generator, so a failed upstream request cannot
publish partial data.
