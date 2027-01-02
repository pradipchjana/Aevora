export type Vector3 = [number, number, number];
export type Easing = "linear" | "ease-in" | "ease-out" | "ease-in-out";
export type ObjectType =
  | "sphere" | "box" | "plane" | "cylinder" | "torus" | "text" | "particles"
  | "model" | "instances";
export type MaterialPreset =
  | "cartoon" | "stylized_metal" | "plastic" | "glass" | "water"
  | "emissive" | "organic" | "toon";

export interface SceneMaterial {
  type: "standard" | "basic" | "phong";
  preset: MaterialPreset | null;
  color: string;
  roughness: number | null;
  metalness: number | null;
  transmission: number | null;
  ior: number | null;
  subsurface: number | null;
  toonSteps: number;
  opacity: number;
  transparent: boolean;
  emissive: string;
  emissiveIntensity: number;
  wireframe: boolean;
  texture: string | null;
}

export interface SceneObject {
  id: string;
  type: ObjectType;
  position: Vector3;
  rotation: Vector3;
  scale: Vector3;
  modelAsset: string | null;
  instanceOf: string | null;
  instanceCount: number;
  instanceSpacing: Vector3;
  material: SceneMaterial | null;
  castShadow: boolean;
  receiveShadow: boolean;
  dimensions: Vector3;
  radius: number;
  radiusTop: number;
  radiusBottom: number;
  height: number;
  tube: number;
  text: string | null;
  textSize: number;
  particleCount: number;
  spread: number;
}

export interface SceneLight {
  type: "ambient" | "directional" | "point" | "spot";
  color: string;
  intensity: number;
  position: Vector3;
  target: Vector3;
  castShadow: boolean;
  angle: number;
  distance: number;
  decay: number;
}

export interface SceneAnimation {
  target: string;
  property:
    | "position"
    | "rotation"
    | "scale"
    | "opacity"
    | "material.color"
    | "material.roughness"
    | "material.metalness"
    | "material.emissiveIntensity"
    | "camera.position"
    | "camera.lookAt"
    | "camera.fov"
    | "camera.focalLength";
  from: number | string | Vector3;
  to: number | string | Vector3;
  start: number;
  end: number;
  easing: Easing;
}

export interface SceneDocument {
  schemaVersion: "1.0";
  sceneId: string;
  duration: number;
  fps: number;
  resolution: { width: number; height: number };
  camera: {
    position: Vector3;
    lookAt: Vector3;
    fov: number;
    focalLength: number | null;
    trackTarget: string | null;
    near: number;
    far: number;
  };
  renderSettings: {
    engine: "eevee";
    samples: number;
    quality: "preview" | "standard" | "high";
    shadowQuality: "low" | "medium" | "high";
    motionBlur: boolean;
  };
  objects: SceneObject[];
  lights: SceneLight[];
  animations: SceneAnimation[];
  style: {
    name: string;
    background: string;
    lightingPreset: "custom" | "soft_cinematic" | "three_point" | "underwater";
    defaultMaterial: SceneMaterial;
  };
  environment: {
    fogColor: string | null;
    fogNear: number;
    fogFar: number;
    volumetricDensity: number;
  };
  transition: "cut" | "fade" | "dissolve";
  transitionDuration: number;
  assets: Record<string, string>;
}

export interface RenderRequest {
  action: "render";
  scene: SceneDocument;
  frames: number[];
  outputDir: string;
  assets: Record<string, string>;
}

export interface RenderedFrame {
  frameIndex: number;
  path: string;
}
