from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

Vector2 = tuple[float, float]
Vector3 = tuple[float, float, float]
AnimationValue = float | str | Vector3
Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Resolution(StrictModel):
    width: int = Field(gt=0, le=4096)
    height: int = Field(gt=0, le=4096)


class Material(StrictModel):
    type: Literal["standard", "basic", "phong"] = "standard"
    color: Color = "#ffffff"
    roughness: float = Field(default=0.7, ge=0, le=1)
    metalness: float = Field(default=0, ge=0, le=1)
    opacity: float = Field(default=1, ge=0, le=1)
    transparent: bool = False
    emissive: Color = "#000000"
    emissive_intensity: float = Field(default=0, ge=0, alias="emissiveIntensity")
    wireframe: bool = False
    texture: str | None = None


class VisualStyle(StrictModel):
    name: str = "cinematic"
    background: Color = "#101522"
    default_material: Material = Field(default_factory=Material, alias="defaultMaterial")


class SceneObject(StrictModel):
    id: str = Field(min_length=1)
    type: Literal["sphere", "box", "plane", "cylinder", "torus", "text", "particles"]
    position: Vector3 = (0, 0, 0)
    rotation: Vector3 = (0, 0, 0)
    scale: Vector3 = (1, 1, 1)
    material: Material | None = None
    cast_shadow: bool = Field(default=True, alias="castShadow")
    receive_shadow: bool = Field(default=True, alias="receiveShadow")
    dimensions: Vector3 = (1, 1, 1)
    radius: float = Field(default=1, gt=0)
    radius_top: float = Field(default=1, gt=0, alias="radiusTop")
    radius_bottom: float = Field(default=1, gt=0, alias="radiusBottom")
    height: float = Field(default=1, gt=0)
    tube: float = Field(default=0.25, gt=0)
    text: str | None = None
    text_size: float = Field(default=0.5, gt=0, alias="textSize")
    particle_count: int = Field(default=100, gt=0, le=100_000, alias="particleCount")
    spread: float = Field(default=5, gt=0)

    @model_validator(mode="after")
    def validate_geometry(self) -> SceneObject:
        if self.type == "text" and self.text is None:
            raise ValueError("Text objects require a 'text' value")
        return self


class Light(StrictModel):
    type: Literal["ambient", "directional", "point", "spot"]
    color: Color = "#ffffff"
    intensity: float = Field(default=1, ge=0)
    position: Vector3 = (0, 5, 5)
    target: Vector3 = (0, 0, 0)
    cast_shadow: bool = Field(default=False, alias="castShadow")
    angle: float = Field(default=0.8, gt=0, le=1.5707963267948966)
    distance: float = Field(default=0, ge=0)
    decay: float = Field(default=2, ge=0)


class Camera(StrictModel):
    position: Vector3 = (0, 0, 10)
    look_at: Vector3 = Field(default=(0, 0, 0), alias="lookAt")
    fov: float = Field(default=45, gt=0, lt=180)
    near: float = Field(default=0.1, gt=0)
    far: float = Field(default=1000, gt=0)

    @model_validator(mode="after")
    def validate_clip_planes(self) -> Camera:
        if self.far <= self.near:
            raise ValueError("camera.far must be greater than camera.near")
        return self


class Animation(StrictModel):
    target: str = Field(min_length=1)
    property: Literal[
        "position",
        "rotation",
        "scale",
        "opacity",
        "material.color",
        "material.roughness",
        "material.metalness",
        "material.emissiveIntensity",
        "camera.position",
        "camera.lookAt",
    ]
    from_value: AnimationValue = Field(
        validation_alias=AliasChoices("from", "from_value"), serialization_alias="from"
    )
    to_value: AnimationValue = Field(
        validation_alias=AliasChoices("to", "to_value"), serialization_alias="to"
    )
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    easing: Literal["linear", "ease-in", "ease-out", "ease-in-out"] = "linear"

    @model_validator(mode="after")
    def validate_interval(self) -> Animation:
        if self.end <= self.start:
            raise ValueError("Animation end must be greater than start")
        vector_properties = {"position", "rotation", "scale", "camera.position", "camera.lookAt"}
        if self.property in vector_properties and (
            not isinstance(self.from_value, tuple) or not isinstance(self.to_value, tuple)
        ):
            raise ValueError(f"{self.property} animations require 3D vector values")
        scalar_properties = {
            "opacity",
            "material.roughness",
            "material.metalness",
            "material.emissiveIntensity",
        }
        if self.property in scalar_properties and (
            not isinstance(self.from_value, float | int)
            or not isinstance(self.to_value, float | int)
        ):
            raise ValueError(f"{self.property} animations require numeric values")
        if self.property == "material.color" and (
            not isinstance(self.from_value, str) or not isinstance(self.to_value, str)
        ):
            raise ValueError("material.color animations require color strings")
        if self.property == "material.color" and any(
            not re.fullmatch(r"#[0-9a-fA-F]{6}$", value)
            for value in (self.from_value, self.to_value)
            if isinstance(value, str)
        ):
            raise ValueError("material.color animation values must be six-digit hex colors")
        if self.property in {"opacity", "material.roughness", "material.metalness"} and any(
            not 0 <= value <= 1
            for value in (self.from_value, self.to_value)
            if isinstance(value, float | int)
        ):
            raise ValueError(f"{self.property} animation values must be between 0 and 1")
        return self


class Environment(StrictModel):
    fog_color: Color | None = Field(default=None, alias="fogColor")
    fog_near: float = Field(default=1, ge=0, alias="fogNear")
    fog_far: float = Field(default=100, gt=0, alias="fogFar")


class SceneDocument(StrictModel):
    schema_version: Literal["1.0"] = Field(alias="schemaVersion")
    scene_id: str = Field(min_length=1, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$", alias="sceneId")
    duration: float = Field(gt=0)
    fps: int = Field(gt=0, le=120)
    resolution: Resolution = Field(default_factory=lambda: Resolution(width=1280, height=720))
    camera: Camera = Field(default_factory=Camera)
    objects: list[SceneObject] = Field(default_factory=list)
    lights: list[Light] = Field(default_factory=list)
    animations: list[Animation] = Field(default_factory=list)
    style: VisualStyle = Field(default_factory=VisualStyle)
    environment: Environment = Field(default_factory=Environment)
    transition: Literal["cut", "fade", "dissolve"] = "cut"
    transition_duration: float = Field(default=0, ge=0, alias="transitionDuration")
    assets: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_scene_references(self) -> SceneDocument:
        ids = [obj.id for obj in self.objects]
        if len(ids) != len(set(ids)):
            raise ValueError("Object IDs must be unique within a scene")
        object_ids = set(ids)
        for animation in self.animations:
            if animation.end > self.duration:
                raise ValueError(f"Animation for '{animation.target}' ends after scene duration")
            if animation.target == "camera":
                if not animation.property.startswith("camera."):
                    raise ValueError("Camera animations must use a camera.* property")
            elif animation.target not in object_ids:
                raise ValueError(f"Animation target '{animation.target}' does not exist")
            if animation.property.startswith("camera.") and animation.target != "camera":
                raise ValueError("Camera properties must target 'camera'")
            if animation.target != "camera" and animation.property.startswith("material."):
                target = next(obj for obj in self.objects if obj.id == animation.target)
                material = target.material or self.style.default_material
                if target.type in {"text", "particles"} and animation.property not in {
                    "opacity",
                    "material.color",
                }:
                    raise ValueError(
                        f"{animation.property} is not supported on {target.type} objects"
                    )
                if (
                    animation.property in {"material.roughness", "material.metalness"}
                    and material.type != "standard"
                ):
                    raise ValueError(
                        f"{animation.property} requires a standard material on '{target.id}'"
                    )
                if animation.property == "material.emissiveIntensity" and material.type not in {
                    "standard",
                    "phong",
                }:
                    raise ValueError(
                        f"{animation.property} requires a standard or phong material "
                        f"on '{target.id}'"
                    )
        asset_ids = set(self.assets)
        for obj in self.objects:
            if obj.material and obj.material.texture and obj.material.texture not in asset_ids:
                raise ValueError(f"Unknown texture asset '{obj.material.texture}'")
        default_texture = self.style.default_material.texture
        if default_texture and default_texture not in asset_ids:
            raise ValueError(f"Unknown texture asset '{default_texture}'")
        if self.environment.fog_far <= self.environment.fog_near:
            raise ValueError("environment.fogFar must be greater than fogNear")
        if self.transition_duration * 2 > self.duration:
            raise ValueError("transitionDuration cannot exceed half the scene duration")
        return self
