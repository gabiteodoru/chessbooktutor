# chessbook

See `README.md` for goals, Lichess API behavior, and how to interpret scores.

## Running Python

- Always use `uv`. Plain `python3` doesn't have `chess` or the other dependencies installed.
- Scripts: `uv run fetch_evals.py`. Dependencies are declared in the `# /// script` block at the top of each script, so new scripts need their own block.
- One-off commands: `uv run --with chess python -c "..."` (add another `--with` for each extra package).
