import asyncio
import json

import typer
from rich import print
from rich.table import Table

from videoforge import VideoForge
from videoforge.providers.image.base import ImageRequest
from videoforge.providers.music.base import MusicRequest

app = typer.Typer(help="Local-first agentic video generation SDK")
providers_app = typer.Typer(help="Inspect multimodal providers")
assets_app = typer.Typer(help="List and validate project assets")
generate_app = typer.Typer(help="Generate or import multimodal assets")
app.add_typer(providers_app, name="providers")
app.add_typer(assets_app, name="assets")
app.add_typer(generate_app, name="generate")


@providers_app.command("list")
def providers_list():
    forge = VideoForge()
    table = Table("Modality", "Provider", "Model", "Local", "Generation")
    for provider in forge.provider_registry.list():
        table.add_row(
            provider.capabilities.modality,
            provider.provider_id,
            provider.model or "not configured",
            str(provider.capabilities.local),
            str(provider.capabilities.generation),
        )
    print(table)


@providers_app.command("check")
def providers_check():
    async def run():
        forge = VideoForge()
        table = Table("Provider", "Available", "Details")
        for provider in forge.provider_registry.list():
            try:
                state = provider.check()
                details = state.get("reason") or (
                    f"{len(state.get('voices', []))} installed voice(s)"
                    if "voices" in state
                    else "ready"
                )
                table.add_row(
                    f"{provider.capabilities.modality}/{provider.provider_id}",
                    str(state.get("available", False)),
                    details,
                )
            except (OSError, RuntimeError, ValueError) as exc:
                table.add_row(
                    f"{provider.capabilities.modality}/{provider.provider_id}", "False", str(exc)
                )
        try:
            models = await forge.llm.list_models()
            names = ", ".join(item["name"] for item in models) or "No models installed"
            table.add_row("text/ollama", "True", names)
        except Exception as exc:
            table.add_row("text/ollama", "False", f"Local Ollama unavailable: {exc}")
        print(table)

    asyncio.run(run())


@assets_app.command("list")
def assets_list(project_id: str):
    forge = VideoForge()
    try:
        assets = forge.store.assets(project_id)
    except KeyError as exc:
        print(f"[red]{exc}[/red]")
        raise typer.Exit(2)
    table = Table("ID", "Type", "Scene", "Provider", "Bytes", "SHA-256", "Path")
    for item in assets:
        table.add_row(
            item["asset_id"],
            item["asset_type"],
            item["scene_id"] or "project",
            item["provider"] or "",
            str(item["file_size"]),
            item["sha256"][:12],
            item["file_path"],
        )
    print(table)


@assets_app.command("validate")
def assets_validate(project_id: str):
    forge = VideoForge()
    try:
        results = forge.open(project_id).assets.validate_all()
    except KeyError as exc:
        print(f"[red]{exc}[/red]")
        raise typer.Exit(2)
    for result in results:
        print(
            f"{'[green]valid[/green]' if result['valid'] else '[red]invalid[/red]'} {result['asset_id']} · {result['path']}"
        )
    if any(not result["valid"] for result in results):
        raise typer.Exit(1)


@generate_app.command("narration")
def generate_narration(
    project_id: str,
    scene: str | None = typer.Option(None, help="Generate one scene's narration"),
    text: str | None = typer.Option(None, help="Generate an individual narration segment"),
    voice: str | None = typer.Option(None),
    language: str | None = typer.Option(None),
    speed: int = typer.Option(175, min=80, max=450),
):
    try:
        result = (
            VideoForge()
            .open(project_id)
            .generate_narration(
                text,
                scene_id=scene,
                voice=voice,
                language=language,
                speed=speed,
            )
        )
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        print(f"[red]Narration generation failed:[/red] {exc}")
        raise typer.Exit(1) from exc
    for segment in result["segments"]:
        print(
            f"[green]{segment['asset_id']}[/green] · {segment['file_path']} · {segment.get('duration_seconds')}s"
        )
    if result.get("combined"):
        print(f"Project narration: {result['combined']['file_path']}")


@generate_app.command("images")
def generate_images(
    project_id: str,
    prompt: str = typer.Option(...),
    negative_prompt: str | None = typer.Option(None),
    scene: str | None = typer.Option(None),
    width: int = typer.Option(1024, min=64, max=4096),
    height: int = typer.Option(1024, min=64, max=4096),
    seed: int | None = typer.Option(None),
):
    try:
        result = (
            VideoForge()
            .open(project_id)
            .generate_image(
                ImageRequest(prompt, negative_prompt, width, height, seed=seed),
                scene_id=scene,
            )
        )
        print(f"[green]{result['file_path']}[/green]")
    except (KeyError, OSError, RuntimeError, ValueError) as exc:
        print(f"[red]Image generation failed:[/red] {exc}")
        raise typer.Exit(1) from exc


@generate_app.command("music")
def generate_music(
    project_id: str,
    prompt: str | None = typer.Option(None),
    duration: float = typer.Option(30.0, min=0.1),
    file: str | None = typer.Option(None, help="Import an existing music file"),
    mood: str | None = typer.Option(None),
    genre: str | None = typer.Option(None),
    seed: int | None = typer.Option(None),
):
    try:
        video = VideoForge().open(project_id)
        if file:
            result = video.assets.import_file(file, "music")
        elif prompt:
            result = video.generate_music(MusicRequest(prompt, duration, mood, genre, seed=seed))
        else:
            raise ValueError("Provide --file to import audio or --prompt to request generation")
        print(f"[green]{result['file_path']}[/green]")
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        print(f"[red]Music operation failed:[/red] {exc}")
        raise typer.Exit(1) from exc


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
    if data.get("asset_jobs"):
        asset_table = Table("Provider", "Status", "Attempts", "Asset", "Error")
        for item in data["asset_jobs"]:
            asset_table.add_row(
                f"{item['provider']} / {item['model'] or ''}",
                item["status"],
                str(item["retry_count"]),
                item["asset_id"] or "",
                item["error"] or "",
            )
        print(asset_table)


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
