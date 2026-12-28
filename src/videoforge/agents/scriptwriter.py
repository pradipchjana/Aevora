import json
from videoforge.core.agent import Agent
from videoforge.models import ScriptDocument


class ScriptwriterAgent(Agent):
    name = "scriptwriter"

    def __init__(self, llm):
        self.llm = llm

    async def run(self, state):
        prompt = f"""
Create a concise, factual video narration plan for this request:
{state['user_prompt']}

Return JSON matching this shape:
{{
  "title": "string",
  "target_duration_seconds": 45,
  "audience": "general",
  "sections": [
    {{"heading":"string","narration":"spoken narration","estimated_seconds":10}}
  ]
}}
Use 3 to 6 sections. Ensure estimated section durations approximately add up to target duration.
"""
        raw = await self.llm.generate(
            system="You are a professional educational video scriptwriter. Return valid JSON only.",
            prompt=prompt,
        )
        document = ScriptDocument.model_validate(json.loads(raw))
        return {"script": document}
