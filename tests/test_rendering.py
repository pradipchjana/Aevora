import json
import shutil
import struct
import subprocess
import zlib
from pathlib import Path

import pytest
from pydantic import ValidationError

from aevora import Aevora
from aevora.core.persistence import ProjectStore
from aevora.models import SceneManifest
from aevora.rendering.backend import ThreeJSRenderer, sha256_file
from aevora.rendering.blender import BlenderRenderer, create_renderer
from aevora.rendering.blender_mcp import BlenderMCPRenderer
from aevora.rendering.schema import SceneDocument


def write_texture_png(path: Path, color: tuple[int, int, int]) -> None:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data))
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">2I5B", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\0" + bytes(color)))
        + chunk(b"IEND", b"")
    )


def scene_data(scene_id: str = "motion", color: str = "#ff4422") -> dict:
    return {
        "schemaVersion": "1.0",
        "sceneId": scene_id,
        "duration": 1,
        "fps": 2,
        "resolution": {"width": 96, "height": 72},
        "camera": {
            "position": [0, 0, 5],
            "lookAt": [0, 0, 0],
            "fov": 45,
        },
        "objects": [
            {
                "id": "subject",
                "type": "box",
                "dimensions": [1.5, 1, 0.6],
                "material": {"color": color, "roughness": 0.5},
            },
        ],
        "lights": [{"type": "ambient", "intensity": 1}],
        "animations": [
            {
                "target": "subject",
                "property": "rotation",
                "from": [0, 0, 0],
                "to": [0, 1.2, 0],
                "start": 0,
                "end": 1,
                "easing": "linear",
            },
            {
                "target": "camera",
                "property": "camera.position",
                "from": [0, 0, 5],
                "to": [1, 0, 5],
                "start": 0,
                "end": 1,
                "easing": "ease-in-out",
            },
        ],
    }


def test_scene_manifest_validates_geometry_and_animation_references():
    scene = SceneDocument.model_validate(scene_data())
    assert scene.objects[0].type == "box"
    assert scene.animations[0].to_value == (0, 1.2, 0)

    invalid = scene_data()
    invalid["objects"][0]["type"] = "pyramid"
    with pytest.raises(ValidationError):
        SceneDocument.model_validate(invalid)


def test_vertical_scene_defaults_stylised_materials_and_camera_controls():
    data = scene_data()
    data.pop("resolution")
    data["objects"][0]["material"] = {"preset": "toon", "toonSteps": 5}
    data["camera"]["trackTarget"] = "subject"
    data["animations"] = [
        {
            "target": "camera",
            "property": "camera.focalLength",
            "from": 35,
            "to": 50,
            "start": 0,
            "end": 1,
        }
    ]

    scene = SceneDocument.model_validate(data)

    assert (scene.resolution.width, scene.resolution.height) == (1080, 1920)
    assert scene.render_settings.samples == 64
    assert scene.objects[0].material.preset == "toon"
    assert scene.animations[0].property == "camera.focalLength"


def test_threejs_renders_geometry_node_instance_primitives(tmp_path):
    data = scene_data()
    data["objects"].append(
        {
            "id": "row",
            "type": "instances",
            "instanceOf": "subject",
            "instanceCount": 4,
            "instanceSpacing": [1.5, 0, 0],
        }
    )
    scene = SceneDocument.model_validate(data)

    frames = ThreeJSRenderer().render_frames(scene, [0], tmp_path / "instances", tmp_path)

    assert len(frames) == 1
    ThreeJSRenderer.validate_png(frames[0], 96, 72)


def test_renderer_factory_prefers_configured_mcp_without_implicit_fallback(tmp_path):
    project_dir = tmp_path / "mcp-project"
    project_dir.mkdir()
    (project_dir / "blender-mcp.json").write_text(
        json.dumps({"command": "missing-mcp-command", "args": []}),
        encoding="utf-8",
    )

    assert isinstance(create_renderer("blender", project_dir), BlenderMCPRenderer)
    assert isinstance(create_renderer("blender-cli", project_dir), BlenderRenderer)

    with pytest.raises(RuntimeError, match="command 'missing-mcp-command' was not found"):
        create_renderer("blender", project_dir).configuration_hash()

    (project_dir / "blender-mcp.json").write_text(
        json.dumps({"env": {"BLENDER_HOST": "0.0.0.0"}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="loopback"):
        BlenderMCPRenderer(project_dir)


def test_existing_storyboard_manifest_accepts_nested_versioned_render_scene():
    manifest = SceneManifest.model_validate({
        "project_title": "Nested demo",
        "scenes": [{
            "id": "motion",
            "title": "Motion",
            "duration_seconds": 1,
            "narration": "A box rotates.",
            "visual_description": "A rotating box.",
            "render": scene_data(),
        }],
    })
    assert isinstance(manifest.scenes[0].render, SceneDocument)
    assert manifest.scenes[0].render.scene_id == manifest.scenes[0].id

    invalid = scene_data()
    invalid["animations"][0]["target"] = "not-an-object"
    with pytest.raises(ValidationError, match="does not exist"):
        SceneDocument.model_validate(invalid)


def test_manifest_rejects_invalid_object_properties_and_animation_values():
    invalid = scene_data()
    invalid["objects"][0] = {"id": "label", "type": "text"}
    with pytest.raises(ValidationError, match="require a 'text'"):
        SceneDocument.model_validate(invalid)

    invalid = scene_data()
    invalid["animations"][0]["to"] = [1, 2]
    with pytest.raises(ValidationError):
        SceneDocument.model_validate(invalid)


def test_renderer_outputs_deterministic_pngs_and_uses_camera_animation(tmp_path):
    renderer = ThreeJSRenderer()
    data = scene_data()
    data["animations"] = [data["animations"][1]]
    scene = SceneDocument.model_validate(data)
    first = renderer.render_frames(scene, [0, 1], tmp_path / "first", tmp_path)
    repeated = renderer.render_frames(scene, [1], tmp_path / "repeated", tmp_path)

    assert first[0].read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    renderer.validate_png(first[0], 96, 72)
    assert sha256_file(first[1]) == sha256_file(repeated[0])
    assert sha256_file(first[0]) != sha256_file(first[1])


@pytest.mark.skipif(shutil.which("blender") is None, reason="Blender is not installed")
def test_blender_renderer_outputs_scene_frames(tmp_path):
    data = scene_data()
    data["resolution"] = {"width": 64, "height": 64}
    data["objects"][0]["material"] = {
        "type": "basic",
        "color": "#ff4422",
        "opacity": 0.96,
        "transparent": True,
    }
    data["animations"] = [
        {
            "target": "subject",
            "property": "position",
            "from": [0, 0, 0],
            "to": [1, 0, 0],
            "start": 0,
            "end": 1,
        }
    ]
    scene = SceneDocument.model_validate(data)
    renderer = BlenderRenderer()
    reported = []
    frames = renderer.render_frames(
        scene, [0, 1], tmp_path / "blender", tmp_path,
        on_frame=lambda index, path: reported.append((index, path)),
    )

    assert len(frames) == 2
    assert [index for index, _ in reported] == [0, 1]
    for frame in frames:
        renderer.validate_png(frame, 64, 64)
    assert sha256_file(frames[0]) != sha256_file(frames[1])


@pytest.mark.skipif(shutil.which("blender") is None, reason="Blender is not installed")
def test_blender_renderer_supports_stylised_instances_and_volume(tmp_path):
    data = scene_data("stylised")
    data["resolution"] = {"width": 64, "height": 64}
    data["fps"] = 1
    data["lights"] = []
    data["style"] = {"lightingPreset": "underwater"}
    data["environment"] = {"volumetricDensity": 0.001, "fogColor": "#2b9bc4"}
    data["objects"] = [
        {
            "id": "bubble",
            "type": "sphere",
            "position": [0, 0, 0],
            "material": {"preset": "toon", "color": "#72d9ed", "toonSteps": 4},
        },
        {
            "id": "bubble_row",
            "type": "instances",
            "instanceOf": "bubble",
            "instanceCount": 3,
            "instanceSpacing": [1.5, 0, 0],
        },
        {
            "id": "water",
            "type": "sphere",
            "position": [2, 0, 0],
            "material": {"preset": "water", "color": "#317cb8"},
        },
    ]
    data["animations"] = []
    scene = SceneDocument.model_validate(data)

    frames = BlenderRenderer().render_frames(scene, [0], tmp_path / "stylised", tmp_path)

    assert len(frames) == 1
    BlenderRenderer.validate_png(frames[0], 64, 64)


@pytest.mark.skipif(shutil.which("blender") is None, reason="Blender is not installed")
def test_blender_renderer_renders_a_project_blend_file(tmp_path):
    blend_path = tmp_path / "scenes" / "authored.blend"
    blend_path.parent.mkdir()
    expression = (
        "import bpy; from mathutils import Vector; "
        "bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete(use_global=False); "
        "bpy.ops.mesh.primitive_monkey_add(); "
        "bpy.ops.object.camera_add(location=(0,-6,2)); "
        "camera=bpy.context.object; "
        "camera.rotation_euler=(Vector((0,0,0))-camera.location).to_track_quat('-Z','Y').to_euler(); "
        "bpy.context.scene.camera=camera; "
        "bpy.ops.object.light_add(type='AREA', location=(2,-3,4)); "
        "bpy.context.object.data.energy=500; "
        f"bpy.ops.wm.save_as_mainfile(filepath={str(blend_path)!r})"
    )
    saved = subprocess.run(
        [shutil.which("blender"), "--background", "--factory-startup", "--python-expr", expression],
        capture_output=True,
        text=True,
        check=False,
    )
    assert saved.returncode == 0, saved.stderr
    scene = SceneDocument.model_validate(
        {
            "schemaVersion": "1.0",
            "sceneId": "authored",
            "duration": 1,
            "fps": 1,
            "resolution": {"width": 64, "height": 64},
            "blenderFile": "scenes/authored.blend",
        }
    )

    frames = BlenderRenderer().render_frames(scene, [0], tmp_path / "frames", tmp_path)

    assert frames[0].is_file()
    BlenderRenderer.validate_png(frames[0], 64, 64)


@pytest.mark.asyncio
@pytest.mark.skipif(shutil.which("blender") is None, reason="Blender is not installed")
async def test_project_render_selects_blender_and_reuses_its_frames(tmp_path):
    forge = Aevora(output_dir=tmp_path)
    project_dir = tmp_path / "blender-project"
    project_dir.mkdir()
    forge.store.create_project("blender-project", project_dir, "Blender render test")
    scene = scene_data()
    scene["resolution"] = {"width": 48, "height": 48}
    scene["fps"] = 1
    (project_dir / "scene_manifest.json").write_text(
        json.dumps({"scenes": [{"id": "motion", "render": scene}]}),
        encoding="utf-8",
    )
    project = forge.open("blender-project")

    rendered = await project.render(renderer="blender")
    cached = await project.render(renderer="blender")

    assert rendered[0]["status"] == "completed"
    assert cached[0]["status"] == "cached"
    assert Path(rendered[0]["frames"][0]["output_path"]).is_file()


def test_texture_asset_is_loaded_and_has_project_scoped_paths(tmp_path):
    write_texture_png(tmp_path / "texture.png", (255, 0, 0))
    data = scene_data()
    data["assets"] = {"surface": "texture.png"}
    data["objects"][0]["material"]["texture"] = "surface"
    scene = SceneDocument.model_validate(data)
    rendered = ThreeJSRenderer().render_frames(scene, [0], tmp_path / "output", tmp_path)
    assert rendered[0].is_file()

    data["assets"] = {"surface": "../texture.png"}
    unsafe_scene = SceneDocument.model_validate(data)
    with pytest.raises(ValueError, match="outside its project directory"):
        ThreeJSRenderer.asset_hash(unsafe_scene, tmp_path)


@pytest.mark.asyncio
async def test_render_checkpoints_skip_unchanged_scenes_and_invalidate_only_changed_scene(
    tmp_path,
):
    forge = Aevora(output_dir=tmp_path)
    project_dir = tmp_path / "render-project"
    project_dir.mkdir()
    forge.store.create_project("render-project", project_dir, "renderer test")
    first_scene = scene_data("scene-a")
    second_scene = scene_data("scene-b", "#33aaff")
    write_texture_png(project_dir / "texture.png", (255, 0, 0))
    first_scene["assets"] = {"surface": "texture.png"}
    first_scene["objects"][0]["material"]["texture"] = "surface"
    manifest_path = project_dir / "scene_manifest.json"
    manifest_path.write_text(
        json.dumps({"scenes": [{"id": "scene-a", "render": first_scene},
                               {"id": "scene-b", "render": second_scene}]}),
        encoding="utf-8",
    )
    project = forge.open("render-project")

    initial = await project.render()
    assert [result["status"] for result in initial] == ["completed", "completed"]
    status = forge.store.status("render-project")
    assert status["stages"][-1]["stage_name"] == "rendering"
    assert status["stages"][-1]["status"] == "completed"
    frames = forge.store.rendered_frames(
        "render-project",
        "scene-a",
        status["render_scenes"][0]["input_hash"],
    )
    assert len(frames) == 2
    assert Path(frames[0]["output_path"]).is_file()
    assert frames[0]["sha256"] == sha256_file(Path(frames[0]["output_path"]))

    unchanged = await project.render()
    assert [result["status"] for result in unchanged] == ["cached", "cached"]
    attempts = [
        item["attempt"]
        for item in forge.store.status("render-project")["render_scenes"]
    ]
    assert attempts == [1, 1]

    write_texture_png(project_dir / "texture.png", (0, 255, 0))
    dependency_changed = await project.render()
    assert [result["status"] for result in dependency_changed] == ["completed", "cached"]
    rows = {
        item["scene_id"]: item
        for item in forge.store.status("render-project")["render_scenes"]
    }
    assert rows["scene-a"]["attempt"] == 2
    assert rows["scene-b"]["attempt"] == 1

    first_scene["objects"][0]["material"]["color"] = "#22dd88"
    manifest_path.write_text(
        json.dumps({"scenes": [{"id": "scene-a", "render": first_scene},
                               {"id": "scene-b", "render": second_scene}]}),
        encoding="utf-8",
    )
    changed = await project.render()
    assert [result["status"] for result in changed] == ["completed", "cached"]
    rows = {
        item["scene_id"]: item
        for item in forge.store.status("render-project")["render_scenes"]
    }
    assert rows["scene-a"]["attempt"] == 3
    assert rows["scene-b"]["attempt"] == 1


def test_interrupted_scene_render_recovers_using_existing_frame_checkpoints(tmp_path):
    store = ProjectStore(tmp_path / "runtime.sqlite3")
    project_dir = tmp_path / "project"
    store.create_project("p1", project_dir, "demo")
    run_id = store.start_run("p1")
    store.begin_stage("p1", run_id, "rendering", "stage-hash")
    store.begin_render_scene("p1", run_id, "scene-a", "input-hash", "renderer-hash")
    frame = project_dir / "frame_000000.png"
    frame.parent.mkdir(parents=True)
    frame.write_bytes(b"png")
    store.record_rendered_frame(
        "p1", "scene-a", "input-hash", 0, str(frame), "stored-hash"
    )

    assert store.recover_interrupted("p1") == 2
    status = store.status("p1")
    assert status["render_scenes"][0]["status"] == "pending"
    assert status["render_scenes"][0]["error"] == "Recovered after interrupted process"
    assert store.rendered_frames("p1", "scene-a", "input-hash")[0]["frame_index"] == 0


@pytest.mark.asyncio
async def test_non_renderable_storyboard_is_persisted_as_failed_render_stage(tmp_path):
    forge = Aevora(output_dir=tmp_path)
    project_dir = tmp_path / "legacy-project"
    project_dir.mkdir()
    forge.store.create_project("legacy-project", project_dir, "legacy storyboard")
    (project_dir / "scene_manifest.json").write_text(
        json.dumps({"scenes": [{"id": "scene_01"}]}), encoding="utf-8"
    )

    with pytest.raises(ValueError, match="lack render definitions"):
        await forge.open("legacy-project").render()

    status = forge.store.status("legacy-project")
    assert status["project"]["status"] == "failed"
    assert status["stages"][-1]["stage_name"] == "rendering"
    assert status["stages"][-1]["status"] == "failed"
