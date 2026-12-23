# Code quality configuration

Static analysis runs in two places: Codacy on every pull request, and the
`V2 Tests` workflow (Ruff + Bandit on `v2/`). The configuration lives in the
repository root so both use the same rules.

| File | Used by | What it does |
|---|---|---|
| `.codacy.yml` | Codacy (always) | Excludes `**/tests/**` from **Bandit only**. Bandit's B101 (`assert_used`) flags every pytest assertion; application code keeps every Bandit check. Silences **Lizard** and **Prospector** by excluding every analysed path from those tools (Codacy does not allow disabling a tool from the configuration file): Lizard emits only NLOC/complexity metrics with no configurable threshold, and Prospector's remaining McCabe report duplicates complexity review while its pyflakes checks are already covered by Ruff and Pylint. Excludes `extension/**` from **Biome** because ESLint is the authoritative extension linter and Biome produces Qwik-specific false positives on plain JS. Also excludes two generated files from all analysis: `v2/openapi.json` and `mobile/src/api/schema.d.ts`. CI checks that both match the code. |
| `bandit.yml` | `bandit -c bandit.yml`, CI, and Codacy if "Use configuration file" is on for Bandit | Skips B101 only for files under `tests/`. All other Bandit tests stay on for tests and app code. |
| `ruff.toml` | `ruff check`, CI, and Codacy if "Use configuration file" is on for Ruff | `app` is first-party for both `backend/` and `v2/` (fixes false import-order findings); `S101` is ignored only under `tests/`; FastAPI's `Depends`/`Query`/... are declared immutable for B008 instead of disabling B008; `UP042` (StrEnum) is not applied because it changes `str()` of existing enums. |

v2 also uses `Annotated[..., Depends(...)]` dependencies, FastAPI's recommended
style, which B008 does not flag at all.

## Owner action in Codacy (one-time)

Codacy reads `.codacy.yml` automatically. It only reads tool configuration files
after you enable them on **Code patterns**: select **Ruff**, turn on
**Configuration file**; repeat for **Bandit**. Until then Codacy keeps its own
Ruff settings, which treat `app` in `tests/` as third-party and report import order
there.

Note: with a `.codacy.yml` present, ignore rules set in the Codacy UI ("Ignored
files") no longer apply; put any such paths under `exclude_paths` in the file.

## Dependency security (Trivy)

Codacy runs Trivy against `v2/uv.lock`, `backend/requirements.txt`, and
`mobile/package-lock.json`. Dependencies are kept at or above the first fixed
version reported by Trivy.

- Python pins live in `v2/pyproject.toml` and `backend/requirements.txt`.
  Refresh the lock with `cd v2 && uv lock --upgrade && uv sync --extra test --extra browser`.
- The mobile app uses npm `overrides` in `mobile/package.json` to keep
  transitive packages (`decode-uri-component`, `minimatch`, `image-size`) on
  patched releases that the Expo SDK would otherwise pin to vulnerable
  versions. Run `cd mobile && npm install && npm audit` after changing them.

## Run locally

```bash
cd v2 && uv sync --extra test --extra browser   # installs runtime + test deps
uv pip install ruff bandit                       # lint tools
.venv/bin/ruff check .
.venv/bin/bandit -q -c ../bandit.yml -r app scripts tests
.venv/bin/python -m pytest -q
```
