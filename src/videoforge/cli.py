import asyncio
import os
import typer
from rich import print
from videoforge import VideoForge

app = typer.Typer(help="Local-first agentic video generation SDK")


@app.command()
def doctor():
    async def check():
        forge = VideoForge()
        try:
            await forge.llm.health()
            print(f"[green]Ollama reachable[/green] · model: {forge.llm.model}")
        except Exception as exc:
            print(f"[red]Ollama check failed:[/red] {exc}")
            raise typer.Exit(1)
    asyncio.run(check())


@app.command()
def create(prompt: str, model: str = typer.Option(None, help="Ollama model tag")):
    async def run():
        forge = VideoForge(model=model, on_stage=lambda s: print(f"[cyan]Running {s}...[/cyan]"))
        project = await forge.create(prompt)
        result = await project.run()
        print(f"[green]Project plan created:[/green] {result.project_dir}")
        print(f"Scene manifest: {result.manifest_path}")
        print("[yellow]Rendering is the next implementation milestone.[/yellow]")
    asyncio.run(run())
