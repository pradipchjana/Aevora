import asyncio
import json

import typer
from rich import print
from rich.table import Table

from videoforge import VideoForge

app = typer.Typer(help="Local-first agentic video generation SDK")


@app.command()
def doctor():
    async def check():
        forge = VideoForge()
        try:
            await forge.llm.health()
            print(f"[green]Ollama reachable[/green] · model: {forge.llm.model}")
            print(f"SQLite runtime: {forge.store.database}")
        except Exception as exc:
            print(f"[red]Ollama check failed:[/red] {exc}")
            raise typer.Exit(1)
    asyncio.run(check())


@app.command()
def create(prompt: str, model: str = typer.Option(None, help="Ollama model tag")):
    async def run():
        forge = VideoForge(model=model, on_stage=lambda s: print(f"[cyan]{s}[/cyan]"))
        project = await forge.create(prompt)
        print(f"[green]Created project:[/green] {project.project_id}")
        result = await project.run()
        print(f"[green]Project plan created:[/green] {result.project_dir}")
        print(f"Scene manifest: {result.manifest_path}")
    asyncio.run(run())


@app.command()
def resume(project_id: str, model: str = typer.Option(None, help="Ollama model tag")):
    """Resume a project from its last valid stage checkpoint."""
    async def run():
        forge = VideoForge(model=model, on_stage=lambda s: print(f"[cyan]{s}[/cyan]"))
        try:
            project = forge.open(project_id)
            result = await project.run()
            print(f"[green]Project resumed:[/green] {result.project_dir}")
        except KeyError as exc:
            print(f"[red]{exc}[/red]")
            raise typer.Exit(2)
    asyncio.run(run())


@app.command()
def status(project_id: str):
    """Show persisted project and stage execution state."""
    forge = VideoForge()
    try:
        data = forge.store.status(project_id)
    except KeyError as exc:
        print(f"[red]{exc}[/red]")
        raise typer.Exit(2)
    print(f"[bold]Project[/bold] {project_id} · {data['project']['status']}")
    table = Table("Stage", "Status", "Attempts", "Error")
    for stage in data["stages"]:
        table.add_row(stage["stage_name"], stage["status"], str(stage["attempt"]), stage["error"] or "")
    print(table)


@app.command()
def events(project_id: str, limit: int = typer.Option(50, min=1, max=500)):
    """Print the append-only execution event log as JSON."""
    forge = VideoForge()
    try:
        rows = forge.store.events(project_id, limit)
    except KeyError as exc:
        print(f"[red]{exc}[/red]")
        raise typer.Exit(2)
    print(json.dumps(rows, indent=2))
