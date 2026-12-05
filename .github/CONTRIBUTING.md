# Contributing to ClashMaster

Thanks for your interest! This is an AI research workspace for a Clash Royale
bot targeting top ladder on Null's Royale 16.635.1. Here's how to get involved.

## How to contribute

1. **Fork the repo** and create a feature branch from `main`.
2. **Run the linter** before opening a PR:

   ```bash
   pip install ruff
   ruff check --select F,E9 native_runner crforge_bridge tools
   ruff format --check native_runner crforge_bridge tools
   ```

3. **Run the test suite** (requires `torch` and the native engine):

   ```bash
   pip install -r requirements.txt
   python -m pytest native_runner/tests/ -q
   ```

4. **Open a pull request** against `main`. Describe what changed, why, and how
   you verified it. Include any measured numbers (throughput, win rate, etc.).

## Where to start

- Good first issues are labeled `good first issue` (none yet — feel free to
  suggest some by opening an issue).
- Docs improvements (typos, clarifications, new guides) are always welcome.
- The `ROADMAP.md` and `HANDOFF.md` files describe the current plan and next
  actions — check them before starting a large feature.

## Rules of the road

- **Never promote on crforge.** The native 16.635.1 engine is the only
  promotion gate (≥150 paired native games).
- **Official Supercell servers are out of scope.** This is Null's Royale /
  offline engine research only.
- **Do not commit large artifacts** (APKs, datasets, checkpoints > 50 MB).
- Keep commits focused and use conventional commit prefixes where helpful
  (e.g. `lint:`, `fix:`, `docs:`, `feat:`).

## License

By contributing, you agree that your contributions will be licensed under the
MIT License (see `LICENSE`).
