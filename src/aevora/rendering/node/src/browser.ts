import * as THREE from "three";
import type {
  SceneAnimation,
  SceneDocument,
  SceneObject,
  Vector3,
} from "./contracts.js";
import { easeProgress, interpolateNumber, interpolateVector } from "./animation.js";

declare global {
  interface Window {
    aevoraReady: boolean;
    aevoraRenderFrame: (timestamp: number) => Promise<void>;
  }
}

function vector(value: Vector3): THREE.Vector3 {
  return new THREE.Vector3(value[0], value[1], value[2]);
}

function animationValue(animation: SceneAnimation, time: number): number | string | Vector3 {
  const normalizedTime = (time - animation.start) / (animation.end - animation.start);
  const progress = Math.max(0, Math.min(1, normalizedTime));
  const amount = easeProgress(progress, animation.easing);
  if (typeof animation.from === "number" && typeof animation.to === "number") {
    return interpolateNumber(animation.from, animation.to, amount);
  }
  if (typeof animation.from === "string" && typeof animation.to === "string") {
    return new THREE.Color(animation.from).lerp(new THREE.Color(animation.to), amount).getStyle();
  }
  if (Array.isArray(animation.from) && Array.isArray(animation.to)) {
    return interpolateVector(animation.from as Vector3, animation.to as Vector3, amount);
  }
  throw new Error(`Animation values do not match for ${animation.target}.${animation.property}`);
}

function seededRandom(seedText: string): () => number {
  let seed = 2166136261;
  for (const char of seedText) seed = Math.imul(seed ^ char.charCodeAt(0), 16777619);
  return () => {
    seed += 0x6d2b79f5;
    let value = seed;
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

async function makeMaterial(
  object: SceneObject,
  scene: SceneDocument,
  assets: Record<string, string>,
): Promise<THREE.Material> {
  const material = { ...scene.style.defaultMaterial, ...(object.material ?? {}) };
  let map: THREE.Texture | undefined;
  if (material.texture) {
    const source = assets[material.texture];
    if (!source) throw new Error(`Missing texture asset '${material.texture}'`);
    map = await new THREE.TextureLoader().loadAsync(source);
    map.colorSpace = THREE.SRGBColorSpace;
  }
  if (object.type === "text") {
    const canvas = document.createElement("canvas");
    canvas.width = 1024;
    canvas.height = 256;
    const context = canvas.getContext("2d");
    if (!context) throw new Error("Canvas 2D context is unavailable for text primitive");
    context.clearRect(0, 0, canvas.width, canvas.height);
    if (map?.image instanceof HTMLImageElement) {
      context.drawImage(map.image, 0, 0, canvas.width, canvas.height);
    }
    context.fillStyle = "#ffffff";
    context.font = "bold 96px sans-serif";
    context.textAlign = "center";
    context.textBaseline = "middle";
    context.fillText(object.text ?? "", canvas.width / 2, canvas.height / 2, canvas.width - 32);
    map = new THREE.CanvasTexture(canvas);
    return new THREE.MeshBasicMaterial({
      color: material.color,
      map,
      opacity: material.opacity,
      transparent: true,
      side: THREE.DoubleSide,
    });
  }
  if (object.type === "particles") {
    return new THREE.PointsMaterial({
      color: material.color,
      size: 0.05,
      sizeAttenuation: true,
      map: map ?? null,
      opacity: material.opacity,
      transparent: material.transparent || material.opacity < 1,
    });
  }
  const common = {
    color: material.color,
    opacity: material.opacity,
    transparent: material.transparent || material.opacity < 1,
    wireframe: material.wireframe,
    map: map ?? null,
  };
  if (material.type === "basic") return new THREE.MeshBasicMaterial(common);
  if (material.type === "phong") return new THREE.MeshPhongMaterial({
    ...common,
    emissive: material.emissive,
    emissiveIntensity: material.emissiveIntensity,
  });
  return new THREE.MeshStandardMaterial({
    ...common,
    roughness: material.roughness,
    metalness: material.metalness,
    emissive: material.emissive,
    emissiveIntensity: material.emissiveIntensity,
  });
}

function geometry(object: SceneObject): THREE.BufferGeometry {
  switch (object.type) {
    case "sphere":
      return new THREE.SphereGeometry(object.radius, 32, 24);
    case "box":
      return new THREE.BoxGeometry(...object.dimensions);
    case "plane":
      return new THREE.PlaneGeometry(object.dimensions[0], object.dimensions[1]);
    case "cylinder":
      return new THREE.CylinderGeometry(
        object.radiusTop, object.radiusBottom, object.height, 32,
      );
    case "torus":
      return new THREE.TorusGeometry(object.radius, object.tube, 16, 64);
    case "text":
      return new THREE.PlaneGeometry(object.textSize * 4, object.textSize);
    case "particles": {
      const random = seededRandom(object.id);
      const positions = new Float32Array(object.particleCount * 3);
      for (let i = 0; i < positions.length; i += 3) {
        positions[i] = (random() - 0.5) * object.spread;
        positions[i + 1] = (random() - 0.5) * object.spread;
        positions[i + 2] = (random() - 0.5) * object.spread;
      }
      const points = new THREE.BufferGeometry();
      points.setAttribute("position", new THREE.BufferAttribute(positions, 3));
      return points;
    }
  }
}

function makeObject(
  object: SceneObject,
  material: THREE.Material,
): THREE.Object3D {
  if (object.type === "particles") {
    if (!(material instanceof THREE.PointsMaterial)) {
      throw new Error(`Invalid particle material for '${object.id}'`);
    }
    return new THREE.Points(geometry(object), material);
  }
  if (object.type === "text") {
    return new THREE.Mesh(geometry(object), material);
  }
  const mesh = new THREE.Mesh(geometry(object), material);
  mesh.castShadow = object.castShadow;
  mesh.receiveShadow = object.receiveShadow;
  return mesh;
}

function addLight(scene: THREE.Scene, light: SceneDocument["lights"][number]): void {
  if (light.type === "ambient") {
    scene.add(new THREE.AmbientLight(light.color, light.intensity));
    return;
  }
  if (light.type === "directional") {
    const directional = new THREE.DirectionalLight(light.color, light.intensity);
    directional.position.copy(vector(light.position));
    directional.castShadow = light.castShadow;
    directional.target.position.copy(vector(light.target));
    scene.add(directional, directional.target);
    return;
  }
  if (light.type === "point") {
    const point = new THREE.PointLight(light.color, light.intensity, light.distance, light.decay);
    point.position.copy(vector(light.position));
    point.castShadow = light.castShadow;
    scene.add(point);
    return;
  }
  const spot = new THREE.SpotLight(
    light.color, light.intensity, light.distance, light.angle, 0.2, light.decay,
  );
  spot.position.copy(vector(light.position));
  spot.target.position.copy(vector(light.target));
  spot.castShadow = light.castShadow;
  scene.add(spot, spot.target);
}

function setAnimation(
  animation: SceneAnimation,
  time: number,
  objects: Map<string, THREE.Object3D>,
  materials: Map<string, THREE.Material>,
  camera: THREE.PerspectiveCamera,
): void {
  const value = animationValue(animation, time);
  const asVector = (): THREE.Vector3 => {
    if (!Array.isArray(value)) throw new Error(`Expected vector for ${animation.property}`);
    return vector(value as Vector3);
  };
  if (animation.property === "camera.position") camera.position.copy(asVector());
  else if (animation.property === "camera.lookAt") camera.lookAt(asVector());
  else {
    const target = objects.get(animation.target);
    if (!target) throw new Error(`Animation target '${animation.target}' is missing`);
    if (animation.property === "position") target.position.copy(asVector());
    else if (animation.property === "rotation") {
      const rotation = asVector();
      target.rotation.set(rotation.x, rotation.y, rotation.z);
    }
    else if (animation.property === "scale") target.scale.copy(asVector());
    else {
      const material = materials.get(animation.target);
      if (!material) throw new Error(`Animation target '${animation.target}' has no material`);
      if (animation.property === "opacity") {
        if (typeof value !== "number" || !("opacity" in material)) {
          throw new Error("Opacity animations require a numeric value and a surface material");
        }
        material.opacity = value;
        material.transparent = value < 1;
      } else if (animation.property === "material.color") {
        if (
          typeof value !== "string"
          || !(
            material instanceof THREE.MeshBasicMaterial
            || material instanceof THREE.MeshStandardMaterial
            || material instanceof THREE.MeshPhongMaterial
            || material instanceof THREE.PointsMaterial
          )
        ) {
          throw new Error("Color animations require a color value and a color material");
        }
        material.color.set(value);
      } else {
        if (typeof value !== "number") throw new Error(`Expected number for ${animation.property}`);
        const key = animation.property.slice("material.".length);
        if (key === "roughness" && material instanceof THREE.MeshStandardMaterial) {
          material.roughness = value;
        } else if (key === "metalness" && material instanceof THREE.MeshStandardMaterial) {
          material.metalness = value;
        } else if (
          key === "emissiveIntensity"
          && (
            material instanceof THREE.MeshStandardMaterial
            || material instanceof THREE.MeshPhongMaterial
          )
        ) {
          material.emissiveIntensity = value;
        } else {
          throw new Error(`Material does not support '${key}'`);
        }
      }
    }
  }
}

async function initialize(
  manifest: SceneDocument,
  assets: Record<string, string>,
): Promise<() => Promise<void>> {
  const { width, height } = manifest.resolution;
  const canvas = document.querySelector("canvas");
  if (!canvas) throw new Error("Renderer canvas was not created");
  const renderer = new THREE.WebGLRenderer({
    canvas,
    antialias: true,
    alpha: false,
    preserveDrawingBuffer: true,
  });
  renderer.setPixelRatio(1);
  renderer.setSize(width, height, false);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.shadowMap.autoUpdate = true;
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(manifest.style.background);
  if (manifest.environment.fogColor) {
    scene.fog = new THREE.Fog(
      manifest.environment.fogColor,
      manifest.environment.fogNear,
      manifest.environment.fogFar,
    );
  }
  if (manifest.lights.length === 0) {
    scene.add(new THREE.AmbientLight("#ffffff", 0.7));
    const key = new THREE.DirectionalLight("#ffffff", 1.1);
    key.position.set(4, 6, 8);
    key.castShadow = true;
    scene.add(key);
  } else {
    for (const light of manifest.lights) addLight(scene, light);
  }
  const camera = new THREE.PerspectiveCamera(
    manifest.camera.fov, width / height, manifest.camera.near, manifest.camera.far,
  );
  const baseCameraPosition = vector(manifest.camera.position);
  const baseCameraLookAt = vector(manifest.camera.lookAt);
  const objects = new Map<string, THREE.Object3D>();
  const materials = new Map<string, THREE.Material>();
  const initial = new Map<string, { position: Vector3; rotation: Vector3; scale: Vector3 }>();
  for (const object of manifest.objects) {
    const material = await makeMaterial(object, manifest, assets);
    const mesh = makeObject(object, material);
    mesh.position.copy(vector(object.position));
    mesh.rotation.set(...object.rotation);
    mesh.scale.copy(vector(object.scale));
    scene.add(mesh);
    objects.set(object.id, mesh);
    materials.set(object.id, material);
    initial.set(object.id, {
      position: object.position,
      rotation: object.rotation,
      scale: object.scale,
    });
  }
  const fadeMaterial = new THREE.ShaderMaterial({
    uniforms: {
      color: { value: new THREE.Color(manifest.style.background) },
      opacity: { value: 0 },
      progress: { value: 0 },
      dissolve: { value: manifest.transition === "dissolve" ? 1 : 0 },
      resolution: { value: new THREE.Vector2(width, height) },
    },
    vertexShader: `
      varying vec2 vUv;
      void main() {
        vUv = uv;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
      }
    `,
    fragmentShader: `
      uniform vec3 color;
      uniform float opacity;
      uniform float progress;
      uniform float dissolve;
      uniform vec2 resolution;
      varying vec2 vUv;
      void main() {
        vec2 cell = floor(vUv * resolution);
        float noise = fract(sin(dot(cell, vec2(12.9898, 78.233))) * 43758.5453);
        float coverage = mix(
          opacity,
          smoothstep(progress - 0.015, progress + 0.015, noise),
          dissolve
        );
        gl_FragColor = vec4(color, coverage);
      }
    `,
    transparent: true,
    depthTest: false,
    depthWrite: false,
  });
  const overlayHeight = 2 * Math.tan(THREE.MathUtils.degToRad(manifest.camera.fov) / 2);
  const overlayWidth = overlayHeight * (width / height);
  const fadePlane = new THREE.Mesh(
    new THREE.PlaneGeometry(overlayWidth, overlayHeight),
    fadeMaterial,
  );
  fadePlane.position.set(0, 0, -1);
  fadePlane.renderOrder = 1000;
  const opacityUniform = fadeMaterial.uniforms.opacity;
  const progressUniform = fadeMaterial.uniforms.progress;
  if (!opacityUniform || !progressUniform) {
    throw new Error("Transition shader uniforms were not initialized");
  }
  camera.add(fadePlane);
  const cinematicMaterial = new THREE.ShaderMaterial({
    uniforms: {
      resolution: { value: new THREE.Vector2(width, height) },
    },
    vertexShader: `
      varying vec2 vUv;
      void main() {
        vUv = uv;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
      }
    `,
    fragmentShader: `
      uniform vec2 resolution;
      varying vec2 vUv;
      void main() {
        vec2 centered = vUv - 0.5;
        centered.x *= resolution.x / resolution.y;
        float edge = length(centered) * 1.35;
        float vignette = smoothstep(0.42, 0.82, edge);
        vec2 grainCell = floor(vUv * resolution * 0.55);
        float grain = fract(sin(dot(grainCell, vec2(12.9898, 78.233))) * 43758.5453);
        float grainAmount = (grain - 0.5) * 0.018;
        gl_FragColor = vec4(vec3(grainAmount), vignette * 0.22);
      }
    `,
    transparent: true,
    depthTest: false,
    depthWrite: false,
  });
  const cinematicPlane = new THREE.Mesh(
    new THREE.PlaneGeometry(overlayWidth, overlayHeight),
    cinematicMaterial,
  );
  cinematicPlane.position.set(0, 0, -0.9);
  cinematicPlane.renderOrder = 999;
  camera.add(cinematicPlane);
  scene.add(camera);

  return async () => {
    const time = Math.max(0, Math.min(manifest.duration, window.__aevoraTimestamp ?? 0));
    camera.position.copy(baseCameraPosition);
    camera.lookAt(baseCameraLookAt);
    for (const object of manifest.objects) {
      const target = objects.get(object.id);
      const base = initial.get(object.id);
      if (!target || !base) continue;
      target.position.set(...base.position);
      target.rotation.set(...base.rotation);
      target.scale.set(...base.scale);
    }
    for (const [id, material] of materials) {
      const definition = manifest.objects.find((object) => object.id === id)?.material;
      const initialMaterial = { ...manifest.style.defaultMaterial, ...(definition ?? {}) };
      if (
        material instanceof THREE.MeshBasicMaterial
        || material instanceof THREE.MeshStandardMaterial
        || material instanceof THREE.MeshPhongMaterial
        || material instanceof THREE.PointsMaterial
      ) material.color.set(initialMaterial.color);
      if ("opacity" in material) material.opacity = initialMaterial.opacity;
      if ("roughness" in material) material.roughness = initialMaterial.roughness;
      if ("metalness" in material) material.metalness = initialMaterial.metalness;
      if ("emissiveIntensity" in material) {
        material.emissiveIntensity = initialMaterial.emissiveIntensity;
      }
    }
    for (const animation of manifest.animations) {
      setAnimation(animation, time, objects, materials, camera);
    }
    const transitionTime = manifest.transitionDuration;
    let opacity = 1;
    if (manifest.transition !== "cut" && transitionTime > 0) {
      opacity = Math.min(
        1,
        time / transitionTime,
        Math.max(0, (manifest.duration - time) / transitionTime),
      );
    }
    opacityUniform.value = 1 - opacity;
    progressUniform.value = opacity;
    fadeMaterial.visible = manifest.transition !== "cut" && transitionTime > 0;
    renderer.render(scene, camera);
  };
}

declare global {
  interface Window {
    __aevoraTimestamp?: number;
    __aevoraError?: string;
  }
}

window.aevoraRenderFrame = async (timestamp: number): Promise<void> => {
  window.__aevoraTimestamp = timestamp;
  const manifest = window.__aevoraManifest;
  if (!manifest) throw new Error("Render manifest has not been provided");
  const render = await window.__aevoraInitialize;
  await render();
};

declare global {
  interface Window {
    __aevoraManifest?: SceneDocument;
    __aevoraInitialize: Promise<() => Promise<void>>;
    __aevoraError?: string;
  }
}

window.aevoraReady = false;
window.addEventListener("message", async (event: MessageEvent) => {
  if (event.data?.type !== "aevora:init") return;
  try {
    window.__aevoraManifest = event.data.scene as SceneDocument;
    window.__aevoraInitialize = initialize(
      window.__aevoraManifest,
      event.data.assets as Record<string, string>,
    );
    await window.__aevoraInitialize;
    window.aevoraReady = true;
    window.postMessage({ type: "aevora:ready" }, "*");
  } catch (error) {
    window.postMessage({
      type: "aevora:error",
      message: error instanceof Error ? error.message : String(error),
    }, "*");
    window.__aevoraError = error instanceof Error ? error.message : String(error);
  }
});

export {};
