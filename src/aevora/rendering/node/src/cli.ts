import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { mkdir, readFile } from "node:fs/promises";
import { dirname, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import type { RenderRequest, RenderedFrame, SceneDocument } from "./contracts.js";

const here = dirname(fileURLToPath(import.meta.url));
const nodeRoot = resolve(here, "..");

function jsonResponse(response: ServerResponse, status: number, body: unknown): void {
  response.writeHead(status, { "content-type": "application/json" });
  response.end(JSON.stringify(body));
}

function assetPath(urlPath: string): string | null {
  const relative = decodeURIComponent(urlPath.slice("/three/".length));
  const addonsPrefix = "addons/";
  const base = relative.startsWith(addonsPrefix)
    ? resolve(nodeRoot, "node_modules/three/examples/jsm")
    : resolve(nodeRoot, "node_modules/three/build");
  const requested = resolve(
    base,
    relative.startsWith(addonsPrefix) ? relative.slice(addonsPrefix.length) : relative,
  );
  return requested === base || requested.startsWith(base + sep) ? requested : null;
}

async function serve(request: IncomingMessage, response: ServerResponse): Promise<void> {
  if (request.url === "/") {
    response.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    response.end(`<!doctype html><html><head><meta charset="utf-8">
      <meta name="viewport" content="width=device-width,initial-scale=1">
      <script type="importmap">{"imports":{"three":"/three/three.module.js","three/addons/":"/three/addons/"}}</script>
      <style>html,body{margin:0;width:100%;height:100%;overflow:hidden;background:#000}
      canvas{display:block}</style></head><body><canvas></canvas>
      <script type="module" src="/renderer.js"></script></body></html>`);
    return;
  }
  if (request.url === "/renderer.js" || request.url === "/animation.js") {
    response.writeHead(200, { "content-type": "text/javascript; charset=utf-8" });
    const fileName = request.url === "/renderer.js" ? "browser.js" : "animation.js";
    response.end(await readFile(resolve(here, fileName)));
    return;
  }
  if (request.url?.startsWith("/three/")) {
    const path = assetPath(request.url);
    if (!path) {
      jsonResponse(response, 400, { error: "Invalid module path" });
      return;
    }
    try {
      const contents = await readFile(path);
      response.writeHead(200, { "content-type": "text/javascript; charset=utf-8" });
      response.end(contents);
    } catch {
      jsonResponse(response, 404, { error: "Three.js module not found" });
    }
    return;
  }
  jsonResponse(response, 404, { error: "Not found" });
}

function validateRequest(input: unknown): RenderRequest {
  if (!input || typeof input !== "object") throw new Error("Expected a JSON render request");
  const request = input as Partial<RenderRequest>;
  if (request.action !== "render") throw new Error("Request action must be 'render'");
  const scene = request.scene as SceneDocument | undefined;
  if (!scene || scene.schemaVersion !== "1.0" || !scene.sceneId) {
    throw new Error("A schemaVersion 1.0 scene manifest is required");
  }
  if (!Array.isArray(request.frames) || request.frames.length === 0) {
    throw new Error("At least one frame index is required");
  }
  const frameCount = Math.ceil(scene.duration * scene.fps);
  if (request.frames.some((frame) =>
    !Number.isInteger(frame) || frame < 0 || frame >= frameCount
  )) {
    throw new Error(`Frame indices must be between 0 and ${frameCount - 1}`);
  }
  if (new Set(request.frames).size !== request.frames.length) {
    throw new Error("Frame indices must be unique");
  }
  if (!request.outputDir || !request.assets) throw new Error("outputDir and assets are required");
  return request as RenderRequest;
}

async function render(request: RenderRequest): Promise<RenderedFrame[]> {
  const outputDir = resolve(request.outputDir);
  await mkdir(outputDir, { recursive: true });
  const server = createServer((req, res) => {
    void serve(req, res).catch((error: unknown) => {
      jsonResponse(res, 500, { error: error instanceof Error ? error.message : String(error) });
    });
  });
  await new Promise<void>((resolveListen, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolveListen);
  });
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("Could not start renderer server");
  let browser;
  try {
    browser = await chromium.launch({
      headless: true,
      args: ["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-webgl"],
    });
    const page = await browser.newPage({
      viewport: {
        width: request.scene.resolution.width,
        height: request.scene.resolution.height,
      },
      deviceScaleFactor: 1,
    });
    page.on("pageerror", (error) => {
      process.stderr.write(`Browser renderer error: ${error.message}\n`);
    });
    page.on("console", (message) => {
      if (message.type() === "error") {
        process.stderr.write(`Browser console error: ${message.text()}\n`);
      }
    });
    page.on("response", (response) => {
      if (response.status() >= 400) {
        process.stderr.write(
          `Browser request failed (${response.status()}): ${response.url()}\n`,
        );
      }
    });
    await page.goto(`http://127.0.0.1:${address.port}/`);
    await page.evaluate(
      ({ scene, assets }) => window.postMessage({ type: "aevora:init", scene, assets }, "*"),
      { scene: request.scene, assets: request.assets },
    );
    await page.waitForFunction(
      () => window.aevoraReady || window.__aevoraError !== undefined,
      undefined,
      { timeout: 30_000 },
    );
    const browserError = await page.evaluate(() => window.__aevoraError);
    if (browserError) throw new Error(browserError);
    const frames: RenderedFrame[] = [];
    for (const frameIndex of request.frames) {
      await page.evaluate(
        (timestamp) => window.aevoraRenderFrame(timestamp),
        frameIndex / request.scene.fps,
      );
      const path = resolve(outputDir, `frame_${String(frameIndex).padStart(6, "0")}.png`);
      await page.screenshot({ path, type: "png", animations: "disabled" });
      frames.push({ frameIndex, path });
    }
    return frames;
  } finally {
    if (browser) await browser.close();
    await new Promise<void>((resolveClose, reject) => {
      server.close((error) => error ? reject(error) : resolveClose());
    });
  }
}

async function main(): Promise<void> {
  const chunks: Buffer[] = [];
  for await (const chunk of process.stdin) chunks.push(Buffer.from(chunk));
  const request = validateRequest(JSON.parse(Buffer.concat(chunks).toString("utf8")));
  const frames = await render(request);
  process.stdout.write(JSON.stringify({ frames }));
}

main().catch((error: unknown) => {
  const message = error instanceof Error ? error.stack ?? error.message : String(error);
  process.stderr.write(`${message}\n`);
  process.exitCode = 1;
});
