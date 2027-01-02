import asyncio
import json
from pathlib import Path

import httpx
import typer
from rich import print
from rich.table import Table

from aevora import Aevora
from aevora.evaluator import EvaluatorService
from aevora.evaluator.policies import EvaluationPolicy
from aevora.evaluator.vision import OllamaVisionEvaluator
from aevora.providers.image.base import ImageRequest
from aevora.providers.music.base import MusicRequest

app = typer.Typer(name="aevora", help="Local-first agentic video generation SDK")
providers_app = typer.Typer(help="Inspect multimodal providers")
assets_app = typer.Typer(help="List and validate project assets")
generate_app = typer.Typer(help="Generate or import multimodal assets")
app.add_typer(providers_app, name="providers")
app.add_typer(assets_app, name="assets")
app.add_typer(generate_app, name="generate")


def _evaluation_policy(project_dir: Path, max_attempts: int | None = None) -> EvaluationPolicy:
    config_path = project_dir / "evaluation.json"
    values = json.loads(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
    if max_attempts is not None:
        values["max_repair_attempts"] = max_attempts
    return EvaluationPolicy(**values)


def _print_evaluation(result):
    print(f"[bold]Quality[/bold] {result.status} · {result.score}/100 · {result.evaluation_id}")
    table = Table("Check", "Result", "Severity", "Reason")
    for check in result.checks:
        table.add_row(
            check.name, "pass" if check.passed else "fail", check.severity, check.reason or ""
        )
    print(table)
    if result.failures:
        failure_table = Table("Failure", "Category", "Scene", "Repair", "Description")
        for failure in result.failures:
            failure_table.add_row(
                failure.failure_id,
                failure.category,
                failure.scene_id or "",
                failure.suggested_action or "manual",
                failure.description,
            )
        print(failure_table)


@app.command()
def evaluate(
    project_id: str,
    scene: str | None = typer.Option(None, help="Evaluate one scene"),
    assets: bool = typer.Option(False, help="Evaluate assets only"),
    video: bool = typer.Option(False, help="Include the final MP4"),
    vision_model: str | None = typer.Option(None, help="Optional Ollama vision model"),
):
    try:
        project = Aevora().open(project_id)
        evaluator = EvaluatorService(
            project,
            _evaluation_policy(project.project_dir),
            OllamaVisionEvaluator(vision_model) if vision_model else None,
        )
        if vision_model:
            result = asyncio.run(
                evaluator.evaluate_with_vision(
                    scene,
                    include_assets=True,
                    include_video=video,
                )
            )
        else:
            result = evaluator.evaluate(
                scene,
                include_assets=True,
                include_video=video,
                include_scenes=not assets,
            )
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        print(f"[red]Evaluation failed:[/red] {exc}")
        raise typer.Exit(1) from exc
    _print_evaluation(result)
    if result.status in {"failed", "needs_repair"}:
        raise typer.Exit(1)


@app.command()
def repair(
    project_id: str,
    scene: str | None = typer.Option(None),
    resume: bool = typer.Option(False),
    max_attempts: int | None = typer.Option(None, min=0),
):
    async def run():
        try:
            project = Aevora().open(project_id)
            service = EvaluatorService(
                project, _evaluation_policy(project.project_dir, max_attempts)
            )
            result, actions = await service.repair(scene_id=scene, resume=resume)
        except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
            print(f"[red]Repair failed:[/red] {exc}")
            raise typer.Exit(1) from exc
        for action in actions:
            print(
                f"{action['status']} · {action['action']} · {action.get('scene_id') or action.get('asset_id') or action['failure_id']}"
            )
        _print_evaluation(result)
        if result.status in {"failed", "needs_repair"}:
            raise typer.Exit(1)

    asyncio.run(run())


@app.command("quality-report")
def quality_report(project_id: str):
    try:
        project = Aevora().open(project_id)
        result = EvaluatorService(project, _evaluation_policy(project.project_dir)).evaluate(
            include_video=True
        )
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        print(f"[red]Quality report failed:[/red] {exc}")
        raise typer.Exit(1) from exc
    _print_evaluation(result)


@providers_app.command("list")
def providers_list():
    forge = Aevora()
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
        forge = Aevora()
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
        except httpx.HTTPError as exc:
            table.add_row("text/ollama", "False", f"Local Ollama unavailable: {exc}")
        print(table)

    asyncio.run(run())


@assets_app.command("list")
def assets_list(project_id: str):
    forge = Aevora()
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
    forge = Aevora()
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


@assets_app.command("import-model")
def import_model(
    project_id: str,
    file: str = typer.Option(..., help="Local GLB, glTF, FBX, or OBJ model"),
):
    try:
        result = Aevora().open(project_id).import_model(file)
        print(f"[green]{result['asset_id']}[/green] · {result['file_path']}")
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        print(f"[red]Model import failed:[/red] {exc}")
        raise typer.Exit(1) from exc


@generate_app.command("narration")
def generate_narration(
    project_id: str,
    scene: str | None = typer.Option(None, help="Generate one scene's narration"),
    text: str | None = typer.Option(None, help="Generate an individual narration segment"),
    voice: str | None = typer.Option(None),
    language: str | None = typer.Option(None),
    speed: int = typer.Option(175, min=80, max=450),
    provider: str | None = typer.Option(None, help="Registered TTS provider ID"),
):
    try:
        result = (
            Aevora()
            .open(project_id)
            .generate_narration(
                text,
                scene_id=scene,
                voice=voice,
                language=language,
                speed=speed,
                provider_id=provider,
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
            Aevora()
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
    intensity: float | None = typer.Option(None, min=0, max=1),
    seed: int | None = typer.Option(None),
    provider: str | None = typer.Option(None, help="Registered music provider ID"),
):
    try:
        video = Aevora().open(project_id)
        if file:
            result = video.assets.import_file(file, "music")
        elif prompt:
            result = video.generate_music(
                MusicRequest(prompt, duration, mood, genre, intensity, seed=seed),
                provider_id=provider,
            )
        else:
            raise ValueError("Provide --file to import audio or --prompt to request generation")
        print(f"[green]{result['file_path']}[/green]")
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        print(f"[red]Music operation failed:[/red] {exc}")
        raise typer.Exit(1) from exc


@generate_app.command("sound-effects")
def import_sound_effect(
    project_id: str,
    file: str = typer.Option(..., help="Import an approved local sound-effect file"),
    at: float = typer.Option(..., min=0, help="Place the effect at this video time in seconds"),
    volume: float = typer.Option(1.0, min=0, max=10),
):
    try:
        result = Aevora().open(project_id).import_sound_effect(
            file, start_seconds=at, volume=volume
        )
        print(f"[green]{result['file_path']}[/green] · {at:.2f}s")
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        print(f"[red]Sound-effect import failed:[/red] {exc}")
        raise typer.Exit(1) from exc


@app.command("captions")
def generate_captions(
    project_id: str,
    language: str = typer.Option("en", help="WhisperX alignment language code"),
):
    try:
        result = Aevora().open(project_id).generate_subtitles(language)
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        print(f"[red]Caption generation failed:[/red] {exc}")
        raise typer.Exit(1) from exc
    print(f"[green]Generated {result['caption_count']} captions:[/green] {result['path']}")


@app.command()
def compose(
    project_id: str | None = typer.Argument(None),
    project: str | None = typer.Option(None, "--project", help="Project ID"),
    output: str | None = typer.Option(
        None, help="MP4 path (relative to project unless already project-prefixed)"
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
    subtitles: str | None = typer.Option(None, help="SRT file to embed or burn into the video"),
    subtitle_mode: str | None = typer.Option(None, help="Subtitle output: track or burn"),
    loudness_target_lufs: float | None = typer.Option(None, min=-36, max=-5),
    true_peak_db: float | None = typer.Option(None, min=-9, max=0),
):
    """Compose already rendered scene frames into an MP4."""
    selected = project or project_id
    if not selected:
        raise typer.BadParameter("Provide a project ID or --project <project-id>")

    async def run():
        forge = Aevora()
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
                    "subtitles": subtitles,
                    "subtitle_mode": subtitle_mode,
                    "loudness_target_lufs": loudness_target_lufs,
                    "true_peak_db": true_peak_db,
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
        forge = Aevora()
        try:
            await forge.llm.health()
            print(f"[green]Ollama reachable[/green] · model: {forge.llm.model}")
            print(f"SQLite runtime: {forge.store.database}")
        except httpx.HTTPError as exc:
            print(f"[red]Ollama check failed:[/red] {exc}")
            raise typer.Exit(1)

    asyncio.run(check())


@app.command()
def create(prompt: str, model: str = typer.Option(None, help="Ollama model tag")):
    async def run():
        forge = Aevora(model=model, on_stage=lambda s: print(f"[cyan]{s}[/cyan]"))
        project = await forge.create(prompt)
        print(f"[green]Created project:[/green] {project.project_id}")
        try:
            result = await project.run()
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"[red]Project planning failed:[/red] {exc}")
            print(f"You can retry planning with: aevora resume {project.project_id}")
            raise typer.Exit(1) from exc
        print(f"[green]Project plan created:[/green] {result.project_dir}")
        print(f"Scene manifest: {result.manifest_path}")

    asyncio.run(run())


@app.command()
def resume(project_id: str, model: str = typer.Option(None, help="Ollama model tag")):
    """Resume an interrupted project or rendering job."""

    async def run():
        forge = Aevora(model=model, on_stage=lambda s: print(f"[cyan]{s}[/cyan]"))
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
    renderer: str = typer.Option(
        "threejs",
        help="Renderer: threejs, blender (MCP if configured), blender-cli, or blender-mcp",
    ),
):
    """Render scene frames with Three.js or Blender."""
    frame_range = None
    if frames is not None:
        try:
            start, end = (int(value) for value in frames.split(":"))
        except (ValueError, TypeError) as exc:
            raise typer.BadParameter("Frames must use the start:end format, e.g. 0:60") from exc
        frame_range = (start, end)

    async def run():
        forge = Aevora()

        def report_progress(progress):
            step = max(1, progress.total // 20)
            if progress.completed == 1 or progress.completed % step == 0:
                print(
                    f"[cyan]{progress.scene_id}[/cyan] · "
                    f"{progress.completed}/{progress.total} frames"
                )

        try:
            project = forge.open(project_id)
            results = await project.render(
                scene_id=scene,
                frame_range=frame_range,
                renderer=renderer,
                on_progress=report_progress,
            )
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
    forge = Aevora()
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
    if data.get("evaluations"):
        evaluation_table = Table("Evaluation", "Status", "Score", "Started")
        for item in data["evaluations"]:
            evaluation_table.add_row(
                item["evaluation_id"], item["status"], str(item["score"]), item["started_at"] or ""
            )
        print(evaluation_table)
    if data.get("repairs"):
        repair_table = Table("Repair", "Failure", "Action", "Status", "Attempt", "Error")
        for item in data["repairs"]:
            repair_table.add_row(
                item["repair_id"],
                item["failure_id"],
                item["action"],
                item["status"],
                str(item["attempt"]),
                item["error"] or "",
            )
        print(repair_table)


@app.command()
def events(project_id: str, limit: int = typer.Option(50, min=1, max=500)):
    """Print the append-only execution event log as JSON."""
    forge = Aevora()
    try:
        rows = forge.store.events(project_id, limit)
    except KeyError as exc:
        print(f"[red]{exc}[/red]")
        raise typer.Exit(2)
    print(json.dumps(rows, indent=2))
