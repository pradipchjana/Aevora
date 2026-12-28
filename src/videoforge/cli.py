import asyncio
import json

import typer
from rich import print
from rich.table import Table

from videoforge import VideoForge

app = typer.Typer(help="Local-first agentic video generation SDK")


@app.command()
def compose(
    project_id: str | None = typer.Argument(None),
    project: str | None = typer.Option(None, "--project", help="Project ID"),
    output: str | None = typer.Option(
        None, help="MP4 path (relative paths are inside the project)"
    ),
    resume: bool = typer.Option(False, help="Reuse a valid completed composition"),
    fps: int | None = typer.Option(None, min=1, max=120),
    width: int | None = typer.Option(None, min=1),
    height: int | None = typer.Option(None, min=1),
    crf: int | None = typer.Option(None, min=0, max=51),
    preset: str | None = typer.Option(None),
    transition: str | None = typer.Option(None, help="Override manifest: cut, fade or crossfade"),
    narration: str | None = typer.Option(None),
    music: str | None = typer.Option(None),
):
    """Compose already rendered scene frames into an MP4."""
    selected = project or project_id
    if not selected:
        raise typer.BadParameter("Provide a project ID or --project <project-id>")

    async def run():
        forge = VideoForge()
        try:
            values = {
                key: value
                for key, value in {
                    "fps": fps,
                    "width": width,
                    "height": height,
                    "crf": crf,
                    "preset": preset,
                    "transition": transition,
                    "narration": narration,
                    "music": music,
                }.items()
                if value is not None
            }
            result = forge.open(selected).compose(
                output,
                resume=resume,
                config=values or None,
            )
        except KeyError as exc:
            print(f"[red]{exc}[/red]")
            raise typer.Exit(2)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            print(f"[red]Composition failed:[/red] {exc}")
            raise typer.Exit(1) from exc
        print(f"[green]Composition {result['status']}:[/green] {result.get('output_path', output)}")
        if "duration" in result:
            print(
                f"{result['duration']:.2f}s · {result['resolution'][0]}x{result['resolution'][1]} · {result['fps']} FPS"
            )

    asyncio.run(run())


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
        try:
            result = await project.run()
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"[red]Project planning failed:[/red] {exc}")
            print(f"You can retry planning with: videoforge resume {project.project_id}")
            raise typer.Exit(1) from exc
        print(f"[green]Project plan created:[/green] {result.project_dir}")
        print(f"Scene manifest: {result.manifest_path}")

    asyncio.run(run())


@app.command()
def resume(project_id: str, model: str = typer.Option(None, help="Ollama model tag")):
    """Resume an interrupted project or rendering job."""

    async def run():
        forge = VideoForge(model=model, on_stage=lambda s: print(f"[cyan]{s}[/cyan]"))
        try:
            project = forge.open(project_id)
            if project.has_render_scenes():
                results = await project.render()
                print(f"[green]Rendering resumed:[/green] {project.project_dir}")
                for result in results:
                    print(f"{result['scene_id']}: {result['status']}")
            else:
                result = await project.run()
                print(f"[green]Project resumed:[/green] {result.project_dir}")
        except KeyError as exc:
            print(f"[red]{exc}[/red]")
            raise typer.Exit(2)
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"[red]Resume failed:[/red] {exc}")
            raise typer.Exit(1) from exc

    asyncio.run(run())


@app.command()
def render(
    project_id: str,
    scene: str = typer.Option(None, help="Render only this scene ID"),
    frames: str = typer.Option(None, help="Zero-based half-open frame range, e.g. 0:60"),
):
    """Render a project or selected scene using the Three.js backend."""
    frame_range = None
    if frames is not None:
        try:
            start, end = (int(value) for value in frames.split(":"))
        except (ValueError, TypeError) as exc:
            raise typer.BadParameter("Frames must use the start:end format, e.g. 0:60") from exc
        frame_range = (start, end)

    async def run():
        forge = VideoForge()
        try:
            project = forge.open(project_id)
            results = await project.render(scene_id=scene, frame_range=frame_range)
        except KeyError as exc:
            print(f"[red]{exc}[/red]")
            raise typer.Exit(2)
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"[red]Rendering failed:[/red] {exc}")
            raise typer.Exit(1) from exc
        for result in results:
            print(
                f"[green]{result['scene_id']}[/green] · {result['status']} "
                f"· {len(result['frames'])} frame(s)"
            )
            if result["frames"]:
                print(f"Frames: {result['frames'][0]['output_path']}")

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
        table.add_row(
            stage["stage_name"],
            stage["status"],
            str(stage["attempt"]),
            stage["error"] or "",
        )
    print(table)
    if data["render_scenes"]:
        render_table = Table("Scene", "Status", "Attempt", "Error")
        for item in data["render_scenes"]:
            render_table.add_row(
                item["scene_id"], item["status"], str(item["attempt"]), item["error"] or ""
            )
        print(render_table)
    if data.get("compositions"):
        composition_table = Table("Job", "Status", "Output", "Error")
        for item in data["compositions"]:
            composition_table.add_row(
                item["job_id"], item["status"], item["output_path"], item["error"] or ""
            )
        print(composition_table)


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
