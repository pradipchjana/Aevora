export type Vector3 = [number, number, number];
export type Easing = "linear" | "ease-in" | "ease-out" | "ease-in-out";
export type ObjectType = "sphere" | "box" | "plane" | "cylinder" | "torus" | "text" | "particles";

export interface SceneMaterial {
  type: "standard" | "basic" | "phong";
  color: string;
  roughness: number;
  metalness: number;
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
    | "camera.lookAt";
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
    near: number;
    far: number;
  };
  objects: SceneObject[];
  lights: SceneLight[];
  animations: SceneAnimation[];
  style: {
    name: string;
    background: string;
    defaultMaterial: SceneMaterial;
  };
  environment: {
    fogColor: string | null;
    fogNear: number;
    fogFar: number;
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
