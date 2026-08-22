# Contributing to Blue Pencil

Thanks for your interest. Blue Pencil is a personal project shared as-is — it's built to be **forked and customized** more than to accept large feature contributions. That said, bug fixes, small improvements, and questions are welcome.

## Ground rules

- **Keep the gates green.** Every change should pass:
  ```bash
  # Backend
  cd backend && python -m pytest tests/unit -q -m "not legacy"
  cd backend && python -m ruff check app tests

  # Frontend
  cd frontend && npm run lint && npx tsc --noEmit && npm run test:run && npm run build
  ```
- **Tests first.** New behavior should come with a failing test that then passes.
- **The database is synchronous.** Backend handlers that touch MongoDB are plain `def`, not `async def` (see `CLAUDE.md`).
- **No secrets in commits.** Configuration lives in `backend/.env` (git-ignored); never commit an API key. `backend/.env.example` is the template.
- **No dead controls.** A rendered button either acts or doesn't render; every new surface ships its empty/loading/error states.

## Getting set up

See the [Quickstart in the README](README.md#quickstart). macOS specifics — including installing MongoDB — are in [`docs/INSTALL-mac.md`](docs/INSTALL-mac.md).

## Design docs

The `docs/` tree — especially `docs/specs/` and `docs/plans/` — records how the app was designed, wave by wave. It's the best place to understand *why* something is built the way it is before changing it.

## Reporting bugs

Open an issue with what you did, what you expected, and what happened. A `GET /health` response and the relevant Trace Ledger row (if an AI call was involved) help a lot.
