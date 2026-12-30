# Python tooling (uv)

Kingfisher’s Python side projects use **[uv](https://docs.astral.sh/uv/)** as a
workspace. From the repo root:

| Path | Purpose |
|------|---------|
| `pyproject.toml` | Workspace root (`members = analysis, enclosures`) |
| `uv.lock` | Committed lockfile for both members |
| `.venv/` | Shared workspace venv (gitignored) |
| `analysis/pyproject.toml` | Flight DB catalog / health / windows / weather (`numpy`, `matplotlib`, `pyarrow`, `pandas`, `eccodeslib`, `cfgrib`, `xarray`, `herbie-data`) |
| `enclosures/pyproject.toml` | CadQuery case models |
| `hardware/hat/scripts/` | Stdlib only — **no** uv project; KiCad/`pcbnew` = apt |

```bash
# Install uv once (also in deploy/system-rebuild-playbook.md)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Sync workspace (analysis + enclosures) into ./.venv.
# Do not `uv sync --project analysis`: that prunes the shared venv down
# to the analysis package and uninstalls CadQuery's vtk and trame.
uv sync --all-packages

# Analysis CLI
uv run --project analysis python scripts/analyze_flights.py all
uv run --project analysis python scripts/analyze_flights.py serve  # http://0.0.0.0:8765

# JPI EDM-930 post-flight merge (dry-run unless --apply). See docs/jpi-edm930.md.
uv run --project analysis python scripts/analyze_flights.py jpi --jpi FILE.jpi --db FLIGHT.sqlite --flight N --apply

# Post-flight weather (METAR/TAF/ASOS/FD + HRRR/RAP). See docs/analysis/weather.md.
uv run --project analysis python scripts/analyze_flights.py wx-auto --db FLIGHT.sqlite

# Enclosure regen (cwd = script dir so STEP/STL land beside the script)
cd enclosures/case && uv run --project .. python pi5_aviation_case.py
cd enclosures/case && uv run --project .. python validate_case.py
cd enclosures/pod  && uv run --project .. python wing_pod_v3.py
```

Do **not** put KiCad’s `pcbnew` module in the uv venv — use Debian/RPi
`python3-pcbnew` for any PCB API scripts.
