# Three.js rendering (v0.3)

## Install the renderer

The Python SDK keeps orchestration and persistence; the renderer is a strict
TypeScript Node.js backend that uses Three.js in headless Chromium. Install
Node.js 20 or newer, then install the renderer dependencies and browser once:

```bash
cd src/videoforge/rendering/node
npm ci
npm run build
npx playwright install chromium
```

On Linux, install the system libraries required by Playwright as well:
`npx playwright install --with-deps chromium`. Rendering fails explicitly when
Node.js, the compiled backend, or Chromium is unavailable; VideoForge does not
write placeholder images.

## Scene document

Each renderable scene is a JSON document with `schemaVersion: "1.0"`. It can be
the project's `scene_manifest.json`, a scene's `render` property in the
storyboard manifest, or `scenes/<scene-id>/scene.json`. The last form keeps
renderer-specific data separate from the existing storyboard/planning model.
New storyboard generations request a validated nested render document; existing
planning-only manifests remain valid and can be upgraded with per-scene files.
Scene IDs are path-safe identifiers. `assets` maps texture IDs to project-root
relative file paths; referenced local files are embedded in the renderer
request and their content hashes participate in cache invalidation.

The document supports resolution and FPS; camera position/look-at/FOV; spheres,
boxes, planes, cylinders, tori, canvas-textured text and deterministic particle
systems; standard, basic and Phong materials; ambient, directional, point and
spot lights; shadows; background, fog and visual style defaults; transitions;
and object/camera animations. See
[`examples/orbital_demo/scenes/orbital-demo/scene.json`](../examples/orbital_demo/scenes/orbital-demo/scene.json)
for a complete animated example.

Animation times are absolute seconds. Each frame is evaluated from the original
scene state, not the previous frame. Supported properties include transform
vectors, opacity, material color/roughness/metalness/emissive intensity, and
camera position/look-at. Easing is `linear`, `ease-in`, `ease-out`, or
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
hashes in the existing `.videoforge/runtime.sqlite3`.

## Render and resume

Register a renderable manifest in a project already known to VideoForge. To try
the checked-in demo in a fresh workspace, register it once:

```bash
python - <<'PY'
from pathlib import Path
from videoforge import VideoForge

forge = VideoForge()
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
videoforge render <project-id>
videoforge render <project-id> --scene orbital-demo
videoforge render <project-id> --scene orbital-demo --frames 0:60
videoforge status <project-id>
videoforge resume <project-id>
```

`videoforge render` renders all renderable scenes in manifest order. The frame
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
  browser error; inspect `videoforge events <project-id>` and
  `videoforge status <project-id>`. No success-shaped placeholder is created.
- **Current scope:** rendering output is PNG frames. Encode them with
  `videoforge compose <project-id>` after a complete render. Text uses
  browser canvas textures, transitions fade to/from the scene background, and
  rendering uses
  software WebGL via Playwright Chromium, so throughput depends on scene size
  and host resources.

The checked-in demo scene has eight rendered frames under
[`examples/orbital_demo/scenes/orbital-demo/frames/`](../examples/orbital_demo/scenes/orbital-demo/frames/).
