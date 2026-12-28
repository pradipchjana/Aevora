import json

import pytest

from videoforge.agents.storyboard import StoryboardAgent
from videoforge.models import ScriptDocument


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
