"""Whistle Data Project CLI (`wdp`).

Commands grow with the milestones (PLAN.md): archive (M0), claims (M2),
cluster (M3), extract/review/canon (M4), build (M5), daily (Actions).
"""

from pathlib import Path

import typer
import yaml
from dotenv import load_dotenv

load_dotenv()

app = typer.Typer(help="Whistle Data Project pipeline", no_args_is_help=True)

REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCES_FILE = REPO_ROOT / "rules" / "sources.yaml"


@app.command()
def sources() -> None:
    """List the source registry (rules/sources.yaml)."""
    registry = yaml.safe_load(SOURCES_FILE.read_text())
    for source in registry["sources"]:
        typer.echo(f"{source['id']:12} trust={source['base_trust']}  {source['name']}")


@app.command()
def archive(
    match: str = typer.Option(None, "--match", help="match_id, e.g. fd419841"),
    since: str = typer.Option(None, "--since", help="ISO date; all matches since"),
) -> None:
    """Fetch all configured sources into the private archive."""
    # Fetchers land in S2-S4 (T0.4-T0.7); the politeness/store core is in place.
    typer.echo("archive: fetchers not implemented yet (PLAN.md S2-S4)", err=True)
    raise typer.Exit(code=2)


if __name__ == "__main__":
    app()
