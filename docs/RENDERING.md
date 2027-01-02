# Scene rendering

## Three.js renderer

The Python SDK keeps orchestration and persistence; the renderer is a strict
TypeScript Node.js backend that uses Three.js in headless Chromium. Install
Node.js 20 or newer, then install the renderer dependencies and browser once:

```bash
cd src/aevora/rendering/node
npm ci
npm run build
npx playwright install chromium
```

On Linux, install the system libraries required by Playwright as well:
`npx playwright install --with-deps chromium`. Rendering fails explicitly when
Node.js, the compiled backend, or Chromium is unavailable; Aevora does not
write placeholder images.

## Blender renderer

Blender is an optional local renderer for the same versioned scene documents.
Install Blender and make `blender` available on `PATH`, or set
`AEVORA_BLENDER_PATH` to the Blender executable. Blender renders frames with
Eevee; it does not need the Node.js renderer or Playwright. A project may use
`blender.json` to configure the executable and timeout:

```json
{
  "executable": "/path/to/blender",
  "timeout_seconds": 3600
}
```

`AEVORA_BLENDER_PATH` overrides the configured executable. Install Blender
from <https://www.blender.org/download/> or a platform package manager; no
operating-system path is assumed.

```bash
aevora render <project-id> --renderer blender
aevora render <project-id> --renderer blender --scene scene_01
aevora render <project-id> --renderer blender-cli
```

### Blender MCP

When a project contains `blender-mcp.json`, `--renderer blender` uses the
configured Blender MCP server first. Without that file it runs Blender
headlessly. `--renderer blender-cli` always selects headless Blender and
`--renderer blender-mcp` explicitly selects MCP. An MCP configuration or
connection error is reported; Aevora does not silently switch renderers.

Install the optional Python client and `uv`, install/enable the
`mcp-for-blender` add-on in Blender, and keep the add-on server bound to
loopback. MCP executes Python inside the live Blender process; do not expose
its unauthenticated socket on a public or untrusted network.

```bash
pip install -e ".[blender-mcp]"
```

Example `blender-mcp.json`:

```json
{
  "command": "uvx",
  "args": ["mcp-for-blender"],
  "env": {"BLENDER_HOST": "127.0.0.1", "BLENDER_PORT": "9876"},
  "frames_per_call": 1
}
```

The add-on must already be running in Blender. `frames_per_call` controls how
many frames are sent to the live session for each MCP tool call.

For generated scene documents, the renderer builds primitive or imported
geometry, materials, lights, camera, and animations in Blender. To render a
scene you authored in Blender, save it under the project and add its relative
path to that scene's JSON:

```json
{
  "schemaVersion": "1.0",
  "sceneId": "submarine",
  "duration": 5,
  "fps": 30,
  "resolution": {"width": 1080, "height": 1920},
  "blenderFile": "scenes/submarine.blend"
}
```

The `.blend` file must contain an active camera. Its keyed animation is
rendered frame-by-frame; Aevora applies the scene document's output resolution
and FPS. Keep the `.blend` file and any external resources it references inside
the project (or pack those resources into the file). Embedded auto-run scripts
are disabled when Blender is launched. Blender is a renderer here, not an AI
model generator.

Three.js remains the default renderer. Renderer identity and Blender version
participate in frame checkpointing, so changing renderers invalidates cached
frames.

## Scene document

Each renderable scene is a JSON document with `schemaVersion: "1.0"`. Generated
storyboards default to vertical 1080 x 1920 composition at 30 FPS; existing
manifests retain their explicitly configured resolution. It can be
the project's `scene_manifest.json`, a scene's `render` property in the
storyboard manifest, or `scenes/<scene-id>/scene.json`. The last form keeps
renderer-specific data separate from the existing storyboard/planning model.
New storyboard generations request a validated nested render document; existing
planning-only manifests remain valid and can be upgraded with per-scene files.
Scene IDs are path-safe identifiers. `assets` maps asset IDs to project-root
relative file paths; local asset contents participate in cache invalidation.
Import a supported 3D model bundle into the project with:

```bash
aevora assets import-model <project-id> --file ./models/submarine.glb
```

GLB/glTF, FBX and OBJ assets are validated and copied with their referenced
local glTF/OBJ resources or adjacent FBX `.fbm` sidecars. Use the resulting
asset ID in an object's `modelAsset` field and its project-relative file path
in the scene's `assets` map. Three.js supports GLB models; glTF files with
external resources, FBX and OBJ currently require Blender.

The document supports render samples/quality/shadows, camera position/look-at,
tracking, focal length and animation; primitives, repeated Geometry Nodes
instances, text, deterministic particles and imported models; cartoon,
stylized-metal, plastic, glass, water, emissive, organic and toon material
presets; soft-cinematic, three-point and underwater lighting presets; fog and
optional volumetric atmosphere; transitions; and object/camera animations.
Volumetric atmosphere, motion blur, glTF files with external resources, FBX and
OBJ models currently require Blender. See
[`examples/orbital_demo/scenes/orbital-demo/scene.json`](../examples/orbital_demo/scenes/orbital-demo/scene.json)
for a complete animated example.

Animation times are absolute seconds. Each frame is evaluated from the original
scene state, not the previous frame. Supported properties include transform
vectors, opacity, material color/roughness/metalness/emissive intensity, and
camera position/look-at/FOV/focal length. Easing is `linear`, `ease-in`, `ease-out`, or
`ease-in-out`. Frame indices are zero-based; frame ranges use a half-open
`start:end` interval.

The Python/Node JSON request has this shape:

```json
{
  "action": "render",
  "scene": { "schemaVersion": "1.0", "sceneId": "example" },
  "frames": [0, 1],
  "outputDir": "/path/to/project/scenes/example/frames",
  "assets": {}
}
```

The real `scene` field contains the validated document and all defaults; the
Node response returns the rendered frame indices and PNG paths. Python checks
PNG signatures and dimensions, computes SHA-256 hashes, and persists paths and
hashes in the workspace's `.aevora.sqlite3` runtime database.

## Render and resume

Register a renderable manifest in a project already known to Aevora. To try
the checked-in demo in a fresh workspace, register it once:

```bash
python - <<'PY'
from pathlib import Path
from aevora import Aevora

forge = Aevora()
forge.store.create_project(
    "orbital-demo",
    Path("examples/orbital_demo").resolve(),
    "Three.js orbital demonstration",
)
PY
```

Then run against its manifest:

```text
workspace/<project-id>/
  scene_manifest.json
  scenes/
    orbital-demo/
      scene.json
```

Then run:

```bash
aevora render <project-id>
aevora render <project-id> --scene orbital-demo
aevora render <project-id> --scene orbital-demo --frames 0:60
aevora status <project-id>
aevora resume <project-id>
```

`aevora render` renders all renderable scenes in manifest order. The frame
range end is exclusive. A project containing only the older storyboard fields
(narration, visual description and string object labels) is not a renderable
3D manifest; add per-scene `scene.json` files instead of guessing geometry from
prose.

Completed scene inputs are fingerprinted independently using canonical scene
JSON, referenced asset contents and renderer configuration. Unchanged frames
are reused only if the PNG still exists and its saved hash matches. Completed
frames are checkpointed in SQLite; after interruption, valid frames remain
available and failed/incomplete scenes are retried. A changed scene does not
invalidate other scenes. `status` shows rendering stage and scene state.

Python applications can call `await project.render(scene_id="orbital-demo",
frame_range=(0, 60))`; the range is optional.

## Troubleshooting and limitations

- **Renderer is not built:** run `npm ci` and `npm run build` from the renderer
  directory.
- **Playwright executable missing:** run `npx playwright install chromium`;
  on Linux use `--with-deps`.
- **No renderable scene definitions:** the planning/storyboard format is
  intentionally preserved; create the versioned scene document described
  above.
- **Scene fails during rendering:** the CLI reports the scene ID and Node or
  browser error; inspect `aevora events <project-id>` and
  `aevora status <project-id>`. No success-shaped placeholder is created.
- **Current scope:** rendering output is PNG frames. Encode them with
  `aevora compose <project-id>` after a complete render. Text uses
  browser canvas textures, transitions fade to/from the scene background, and
  rendering uses
  software WebGL via Playwright Chromium, so throughput depends on scene size
  and host resources.

The checked-in demo scene has eight rendered frames under
[`examples/orbital_demo/scenes/orbital-demo/frames/`](../examples/orbital_demo/scenes/orbital-demo/frames/).
