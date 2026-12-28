"""Optional Ollama vision evaluator; validates model capability before image upload."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx


class OllamaVisionEvaluator:
    def __init__(self, model: str, base_url: str = "http://localhost:11434"):
        self.model = model
        self.base_url = base_url.rstrip("/")

    async def check(self) -> dict:
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(
                    f"{self.base_url}/api/show", json={"model": self.model}
                )
                response.raise_for_status()
            capabilities = response.json().get("capabilities", [])
        except httpx.HTTPError as exc:
            return {
                "available": False,
                "capabilities": [],
                "reason": f"Could not verify Ollama vision capability: {exc}",
            }
        return {
            "available": "vision" in capabilities,
            "capabilities": capabilities,
            "reason": None
            if "vision" in capabilities
            else "Selected Ollama model does not declare vision capability",
        }

    async def evaluate(self, image_path: Path, description: str) -> dict:
        state = await self.check()
        if not state["available"]:
            raise RuntimeError(state["reason"])
        image = base64.b64encode(image_path.read_bytes()).decode("ascii")
        prompt = (
            "Compare this rendered frame with the scene description. Return JSON only with keys "
            "matches (boolean), missing_objects (array of strings), unexpected_objects (array), "
            "action_visible (boolean), confidence (number 0..1), reason (string). Description: "
            + description
        )
        async with httpx.AsyncClient(timeout=180) as client:
            response = await client.post(
                f"{self.base_url}/api/chat",
                json={
                    "model": self.model,
                    "stream": False,
                    "format": "json",
                    "messages": [{"role": "user", "content": prompt, "images": [image]}],
                },
            )
            response.raise_for_status()
        try:
            result = json.loads(response.json()["message"]["content"])
            if not isinstance(result.get("matches"), bool):
                raise TypeError("matches must be boolean")
            if not 0 <= float(result.get("confidence", -1)) <= 1:
                raise ValueError("confidence must be between 0 and 1")
            return result
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Vision evaluator returned invalid structured JSON: {exc}") from exc
