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
   "transition":"cut"
  }}
 ]
}}
Create one scene per script section. Keep scene IDs sequential. Avoid vague visuals.
"""
        raw = await self.llm.generate(
            system="You are a 3D film director and storyboard artist. Return valid JSON only.",
            prompt=prompt,
        )
        manifest = SceneManifest.model_validate(json.loads(raw))
        return {"manifest": manifest}
