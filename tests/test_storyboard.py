import json

import pytest

from aevora.agents.storyboard import StoryboardAgent
from aevora.models import ScriptDocument


@pytest.mark.asyncio
async def test_storyboard_normalizes_known_renderer_aliases():
    payload = {
        "project_title": "Schema aliases",
        "scenes": [
            {
                "id": "scene_01",
                "title": "Glow",
                "duration_seconds": 2,
                "narration": "A glowing sphere.",
                "visual_description": "A blue glowing sphere.",
                "render": {
                    "schemaVersion": "1.0",
                    "sceneId": "scene_01",
                    "duration": 2,
                    "fps": 24,
                    "objects": [
                        {
                            "id": "orb",
                            "type": "sphere",
                            "material": {"type": "emissive", "color": "#22aaff"},
                        }
                    ],
                    "animations": [
                        {
                            "target": "orb",
                            "property": "rotation",
                            "from": [0, 0, 0],
                            "to": [0, 1, 0],
                            "start": 0,
                            "end": 2,
                            "easing": "easeOutQuad",
                        }
                    ],
                },
            }
        ],
    }

    class Provider:
        async def generate(self, **kwargs):
            return json.dumps(payload)

    script = ScriptDocument(
        title="Schema aliases",
        target_duration_seconds=2,
        sections=[{"heading": "Glow", "narration": "A glowing sphere.", "estimated_seconds": 2}],
    )
    result = await StoryboardAgent(Provider()).run({"script": script})
    scene = result["manifest"].scenes[0].render
    assert scene.objects[0].material.type == "standard"
    assert scene.objects[0].material.emissive == "#22aaff"
    assert scene.animations[0].easing == "ease-out"


@pytest.mark.asyncio
async def test_storyboard_normalizes_metallic_material_aliases():
    payload = {
        "project_title": "Curd",
        "scenes": [{
            "id": "scene_01",
            "title": "Milk",
            "duration_seconds": 2,
            "narration": "Warm the milk.",
            "visual_description": "A metal pot of milk.",
            "render": {
                "objects": [{
                    "id": "pot",
                    "type": "cylinder",
                    "material": {"type": "metallic", "color": "#aaaaaa", "metallic": 0.8},
                }],
                "style": {
                    "defaultMaterial": {"type": "metallic", "metallic": 0.6},
                },
            },
        }],
    }

    class Provider:
        async def generate(self, **kwargs):
            return json.dumps(payload)

    script = ScriptDocument(
        title="Curd",
        target_duration_seconds=2,
        sections=[{"heading": "Milk", "narration": "Warm the milk.", "estimated_seconds": 2}],
    )
    result = await StoryboardAgent(Provider()).run({"script": script})
    scene = result["manifest"].scenes[0].render

    assert scene.objects[0].material.type == "standard"
    assert scene.objects[0].material.metalness == 0.8
    assert scene.style.default_material.type == "standard"
    assert scene.style.default_material.metalness == 0.6


@pytest.mark.asyncio
async def test_storyboard_adds_cinematic_fallbacks_and_title():
    payload = {
        "project_title": "Fallback scene",
        "fps": 24,
        "scenes": [
            {
                "id": "scene_01",
                "title": "A clear subject",
                "duration_seconds": 4,
                "narration": "A subject is explained.",
                "visual_description": "An educational visual.",
                "render": {},
            }
        ],
    }

    class Provider:
        async def generate(self, **kwargs):
            return json.dumps(payload)

    script = ScriptDocument(
        title="Fallback scene",
        target_duration_seconds=4,
        sections=[{
            "heading": "A clear subject",
            "narration": "A subject is explained.",
            "estimated_seconds": 4,
        }],
    )
    result = await StoryboardAgent(Provider()).run({"script": script})
    scene = result["manifest"].scenes[0].render

    assert scene.resolution.width == 1080
    assert scene.resolution.height == 1920
    assert len(scene.lights) == 2
    assert any(obj.type == "torus" for obj in scene.objects)
    assert any(obj.type == "text" and obj.text == "A clear subject" for obj in scene.objects)
    assert any(animation.target == "camera" for animation in scene.animations)
