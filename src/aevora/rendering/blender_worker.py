"""Standalone Blender entry point for project rendering."""

import json
import sys
import traceback
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).parent))
from blender_scene import render_scene_request


def main(request_path):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    blend_file = request.get("blendFile")
    if blend_file:
        bpy.ops.wm.open_mainfile(filepath=blend_file)
    render_scene_request(request, on_frame=_report_frame)


def _report_frame(frame_index, output_path):
    print(
        json.dumps(
            {"event": "frame", "frame_index": frame_index, "output_path": output_path}
        ),
        flush=True,
    )


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1 :]
    try:
        main(arguments[0])
    except Exception:
        Path(arguments[1]).write_text(traceback.format_exc(), encoding="utf-8")
        raise
