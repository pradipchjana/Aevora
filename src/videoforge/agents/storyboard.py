import json

from videoforge.core.agent import Agent
from videoforge.models import SceneManifest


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
 "aspect_ratio":"16:9",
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
    "resolution":{{"width":1920,"height":1080}},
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
    "style":{{"name":"cinematic","background":"#101522"}},
    "transition":"cut"
   }}
  }}
 ]
}}
Create one scene per script section. Keep scene IDs sequential. The nested render
sceneId must match the storyboard id and its duration must match duration_seconds.
Build a distinct, camera-framed 3D composition using only the supported primitives
(sphere, box, plane, cylinder, torus, text, particles), materials and lights.
Use absolute-time animations. Use no asset paths unless assets were provided.
Avoid vague visuals and keep object counts small enough to render efficiently.
"""
        raw = await self.llm.generate(
            system="You are a 3D film director and storyboard artist. Return valid JSON only.",
            prompt=prompt,
        )
        manifest = SceneManifest.model_validate(json.loads(raw))
        return {"manifest": manifest}
