import json

from aevora.core.agent import Agent
from aevora.models import SceneManifest


def _normalize_render_aliases(data: dict) -> dict:
    """Normalize common LLM naming variants into the renderer's strict contract."""
    for scene in data.get("scenes", []):
        render = scene.get("render") if isinstance(scene, dict) else None
        if not isinstance(render, dict):
            continue
        scene_id = str(scene.get("id") or render.get("sceneId") or "scene")
        duration = float(scene.get("duration_seconds") or render.get("duration") or 10)

        render.setdefault("schemaVersion", "1.0")
        render.setdefault("sceneId", scene_id)
        render.setdefault("duration", duration)
        render.setdefault("fps", data.get("fps", 30))
        render.setdefault("resolution", {"width": 1080, "height": 1920})
        render.setdefault("camera", {
            "position": [0, 1, 8],
            "lookAt": [0, 0, 0],
            "fov": 45,
        })
        render.setdefault("objects", [])
        render.setdefault("lights", [])
        render.setdefault("animations", [])

        style = render.setdefault("style", {})
        style.setdefault("name", "cinematic")
        style.setdefault("background", "#101522")
        style.setdefault("lightingPreset", "soft_cinematic")
        style.setdefault("defaultMaterial", {
            "type": "standard",
            "color": "#4f8cff",
            "roughness": 0.5,
            "metalness": 0.15,
        })

        _normalize_material_aliases(style.get("defaultMaterial"))

        objects = render["objects"]
        if not objects:
            objects.append({
                "id": "subject",
                "type": "torus",
                "position": [0, 0.4, 0],
                "rotation": [0.35, 0, 0],
                "scale": [1.15, 1.15, 1.15],
                "material": {
                    "type": "standard",
                    "color": "#6ea8fe",
                    "roughness": 0.25,
                    "metalness": 0.55,
                    "emissive": "#17345c",
                    "emissiveIntensity": 0.25,
                },
                "particleCount": 100,
                "spread": 5,
            })
        if not any(
            isinstance(obj, dict) and obj.get("type") == "text"
            for obj in objects
        ):
            title = str(scene.get("title") or scene.get("heading") or "").strip()
            if title:
                objects.append({
                    "id": "scene_title",
                    "type": "text",
                    "position": [0, -3.15, 0],
                    "text": title,
                    "textSize": 0.58,
                    "material": {
                        "type": "basic",
                        "color": "#ffffff",
                        "opacity": 0.96,
                        "transparent": True,
                    },
                })

        if not render["lights"]:
            render["lights"] = [
                {"type": "ambient", "color": "#dbe9ff", "intensity": 0.65},
                {
                    "type": "directional",
                    "color": "#fff4dc",
                    "intensity": 1.8,
                    "position": [4, 6, 8],
                    "target": [0, 0, 0],
                    "castShadow": True,
                },
            ]

        animations = render["animations"]
        if not any(
            isinstance(animation, dict)
            and animation.get("target") == "camera"
            for animation in animations
        ):
            camera = render["camera"]
            start = list(camera.get("position", [0, 1, 8]))
            end = [float(start[0]) + 0.6, float(start[1]) + 0.15, float(start[2]) - 1.0]
            animations.append({
                "target": "camera",
                "property": "camera.position",
                "from": start,
                "to": end,
                "start": 0,
                "end": duration,
                "easing": "ease-in-out",
            })

        for obj in render.get("objects", []):
            if not isinstance(obj, dict) or not isinstance(obj.get("material"), dict):
                continue
            material = obj["material"]
            _normalize_material_aliases(material)
            if material.get("type") == "emissive":
                material["type"] = "standard"
                material.setdefault("emissive", material.get("color", "#ffffff"))
                material.setdefault("emissiveIntensity", 1.0)
        for animation in render.get("animations", []):
            if not isinstance(animation, dict):
                continue
            easing = animation.get("easing")
            aliases = {
                "easeIn": "ease-in",
                "easeInQuad": "ease-in",
                "easeInCubic": "ease-in",
                "easeOut": "ease-out",
                "easeOutQuad": "ease-out",
                "easeOutCubic": "ease-out",
                "easeInOut": "ease-in-out",
                "easeInOutQuad": "ease-in-out",
                "easeInOutCubic": "ease-in-out",
            }
            if easing in aliases:
                animation["easing"] = aliases[easing]
    return data


def _normalize_material_aliases(material: object) -> None:
    """Translate common Three.js material names into the scene schema."""
    if not isinstance(material, dict):
        return
    if material.get("type") == "metallic":
        material["type"] = "standard"
    if "metallic" in material:
        material.setdefault("metalness", material.pop("metallic"))


class StoryboardAgent(Agent):
    name = "storyboard"

    def __init__(self, llm):
        self.llm = llm

    async def run(self, state):
        script = state["script"].model_dump_json(indent=2)
        prompt = f"""
Convert this script into a cinematic 3D storyboard:
{script}

Return JSON matching:
{{
 "project_title":"string",
 "style":"cinematic 3D",
 "aspect_ratio":"9:16",
 "fps":30,
 "scenes":[
  {{
   "id":"scene_01",
   "title":"string",
   "duration_seconds":10,
   "narration":"exact narration for this scene",
   "visual_description":"specific 3D objects, environment, lighting and action",
   "camera_movement":"slow dolly",
   "objects":["object name"],
   "transition":"cut",
   "render":{{
    "schemaVersion":"1.0",
    "sceneId":"scene_01",
    "duration":10,
    "fps":30,
    "resolution":{{"width":1080,"height":1920}},
    "renderSettings":{{"engine":"eevee","samples":64,"quality":"standard",
      "shadowQuality":"medium","motionBlur":false}},
    "camera":{{"position":[0,1,8],"lookAt":[0,0,0],"fov":45}},
    "objects":[
     {{"id":"main-object","type":"sphere","position":[0,0,0],"scale":[1,1,1],
       "material":{{"type":"standard","color":"#4f8cff","roughness":0.5}}}}
    ],
    "lights":[
     {{"type":"ambient","color":"#ffffff","intensity":0.7}},
     {{"type":"directional","color":"#ffffff","intensity":1.2,
       "position":[4,6,8],"castShadow":true}}
    ],
    "animations":[
     {{"target":"main-object","property":"rotation","from":[0,0,0],
       "to":[0,6.28,0],"start":0,"end":10,"easing":"linear"}}
    ],
    "style":{{"name":"cinematic","background":"#101522",
      "lightingPreset":"soft_cinematic"}},
    "transition":"cut"
   }}
  }}
 ]
}}
Create one scene per script section. Keep scene IDs sequential. The nested render
sceneId must match the storyboard id and its duration must match duration_seconds.
Build a distinct, editorial 3D composition using only the supported primitives
(sphere, box, plane, cylinder, torus, text, particles), materials and lights.
Compose vertically for 9:16: keep the key subject and title within the central
portrait-safe area, with layered foreground and background depth. Use a clear
subject in the foreground, 2 or 3 supporting elements, a deliberate camera
angle, and one restrained motion per subject. Add a short exact title as the
'text' object and keep narration text out of the 3D scene unless it is a short
label. Use absolute-time animations and ease-in-out camera movement.
Use no asset paths unless assets were provided. Avoid vague visuals, flat default
lighting, overly dense particle fields, and object counts above 6.
"""
        raw = await self.llm.generate(
            system="You are a 3D film director and storyboard artist. Return valid JSON only.",
            prompt=prompt,
        )
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise TypeError("Storyboard provider must return a JSON object")
        manifest = SceneManifest.model_validate(_normalize_render_aliases(payload))
        return {"manifest": manifest}
