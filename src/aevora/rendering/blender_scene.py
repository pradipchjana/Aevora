"""Blender scene construction and rendering, shared by CLI and MCP backends."""

import math
import random
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector


def _rgb(value):
    channels = [int(value[index : index + 2], 16) / 255 for index in (1, 3, 5)]
    return tuple(
        channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
        for channel in channels
    )


def _material(spec, assets, fallback_color="#ffffff"):
    spec = spec or {}
    preset = spec.get("preset")
    material = bpy.data.materials.new(name="AevoraMaterial")
    material["aevora_material_type"] = spec.get("type", "standard")
    material["aevora_material_preset"] = preset or ""
    material.diffuse_color = (*_rgb(spec.get("color", fallback_color)), spec.get("opacity", 1))
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    shader = nodes.get("Principled BSDF")
    output = nodes.get("Material Output")
    if preset == "toon":
        if not hasattr(bpy.types, "ShaderNodeShaderToRGB"):
            raise RuntimeError("The toon material preset requires Blender Eevee")
        nodes.remove(shader)
        diffuse = nodes.new("ShaderNodeBsdfDiffuse")
        diffuse.inputs["Color"].default_value = material.diffuse_color
        shader_to_rgb = nodes.new("ShaderNodeShaderToRGB")
        ramp = nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.interpolation = "CONSTANT"
        bands = max(2, min(8, int(spec.get("toonSteps", 4))))
        ramp.color_ramp.elements[0].position = 0.0
        ramp.color_ramp.elements[0].color = (0.12, 0.12, 0.12, 1)
        ramp.color_ramp.elements[1].position = 1.0
        ramp.color_ramp.elements[1].color = material.diffuse_color
        for index in range(1, bands - 1):
            element = ramp.color_ramp.elements.new(index / (bands - 1))
            factor = 0.25 + 0.75 * index / (bands - 1)
            element.color = tuple(channel * factor for channel in material.diffuse_color[:3]) + (1,)
        emission = nodes.new("ShaderNodeEmission")
        links.new(diffuse.outputs["BSDF"], shader_to_rgb.inputs["Shader"])
        links.new(shader_to_rgb.outputs["Color"], ramp.inputs["Fac"])
        links.new(ramp.outputs["Color"], emission.inputs["Color"])
        links.new(emission.outputs["Emission"], output.inputs["Surface"])
        return material

    shader.inputs["Roughness"].default_value = (
        spec["roughness"] if spec.get("roughness") is not None else 0.7
    )
    shader.inputs["Metallic"].default_value = (
        spec["metalness"] if spec.get("metalness") is not None else 0
    )
    if preset == "cartoon":
        shader.inputs["Roughness"].default_value = (
            spec["roughness"] if spec.get("roughness") is not None else 0.8
        )
        shader.inputs["Metallic"].default_value = (
            spec["metalness"] if spec.get("metalness") is not None else 0
        )
    elif preset == "stylized_metal":
        shader.inputs["Roughness"].default_value = (
            spec["roughness"] if spec.get("roughness") is not None else 0.28
        )
        shader.inputs["Metallic"].default_value = (
            spec["metalness"] if spec.get("metalness") is not None else 0.8
        )
    elif preset == "plastic":
        shader.inputs["Roughness"].default_value = (
            spec["roughness"] if spec.get("roughness") is not None else 0.24
        )
        shader.inputs["Metallic"].default_value = 0
    elif preset in {"glass", "water"}:
        shader.inputs["Roughness"].default_value = (
            spec["roughness"]
            if spec.get("roughness") is not None
            else 0.08 if preset == "glass" else 0.2
        )
        shader.inputs["Metallic"].default_value = 0
        transmission_input = shader.inputs.get("Transmission Weight") or shader.inputs.get("Transmission")
        if transmission_input:
            transmission_input.default_value = (
                spec["transmission"]
                if spec.get("transmission") is not None
                else 0.95 if preset == "glass" else 0.7
            )
        ior_input = shader.inputs.get("IOR")
        if ior_input:
            ior_input.default_value = (
                spec["ior"]
                if spec.get("ior") is not None
                else 1.333 if preset == "water" else 1.45
            )
    elif preset == "organic":
        subsurface_input = shader.inputs.get("Subsurface Weight") or shader.inputs.get("Subsurface")
        if subsurface_input:
            subsurface_input.default_value = (
                spec["subsurface"] if spec.get("subsurface") is not None else 0.18
            )
    elif preset == "emissive":
        if spec.get("emissive") in {None, "#000000"}:
            spec["emissive"] = spec.get("color", fallback_color)
        if not spec.get("emissiveIntensity"):
            spec["emissiveIntensity"] = 1.5

    shader.inputs["Base Color"].default_value = material.diffuse_color
    emission_input = shader.inputs.get("Emission Color") or shader.inputs.get("Emission")
    strength_input = shader.inputs.get("Emission Strength")
    if spec.get("type") == "basic":
        shader.inputs["Base Color"].default_value = (0, 0, 0, material.diffuse_color[3])
        if emission_input:
            emission_input.default_value = (*_rgb(spec.get("color", fallback_color)), 1)
        if strength_input:
            strength_input.default_value = 1
        specular_input = shader.inputs.get("Specular IOR Level")
        if specular_input:
            specular_input.default_value = 0
    elif emission_input:
        emission_input.default_value = (*_rgb(spec.get("emissive", "#000000")), 1)
    if strength_input and spec.get("type") != "basic":
        strength_input.default_value = spec.get("emissiveIntensity", 0)
    texture = spec.get("texture")
    if texture:
        image_path = assets.get(texture)
        if not image_path:
            raise ValueError(f"Unknown texture asset '{texture}'")
        image_node = nodes.new("ShaderNodeTexImage")
        image_node.image = bpy.data.images.load(image_path, check_existing=True)
        if spec.get("type") == "basic" and emission_input:
            links.new(image_node.outputs["Color"], emission_input)
        else:
            links.new(image_node.outputs["Color"], shader.inputs["Base Color"])
    if spec.get("transparent") or spec.get("opacity", 1) < 1:
        alpha_input = shader.inputs.get("Alpha")
        if alpha_input:
            alpha_input.default_value = spec.get("opacity", 1)
        if hasattr(material, "surface_render_method"):
            material.surface_render_method = "DITHERED"
    return material


def _new_object(item, default_material, assets):
    kind = item["type"]
    if kind == "sphere":
        bpy.ops.mesh.primitive_uv_sphere_add(
            segments=48, ring_count=24, radius=item.get("radius", 1)
        )
        obj = bpy.context.object
    elif kind == "box":
        bpy.ops.mesh.primitive_cube_add(size=1)
        obj = bpy.context.object
        obj.dimensions = item.get("dimensions", [1, 1, 1])
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    elif kind == "plane":
        bpy.ops.mesh.primitive_plane_add(size=1)
        obj = bpy.context.object
        dimensions = item.get("dimensions", [1, 1, 1])
        obj.scale = (dimensions[0], dimensions[1], 1)
    elif kind == "cylinder":
        bpy.ops.mesh.primitive_cone_add(
            vertices=48,
            radius1=item.get("radiusBottom", 1),
            radius2=item.get("radiusTop", 1),
            depth=item.get("height", 1),
        )
        obj = bpy.context.object
        obj.rotation_euler.x = -math.pi / 2
    elif kind == "torus":
        bpy.ops.mesh.primitive_torus_add(
            major_radius=item.get("radius", 1),
            minor_radius=item.get("tube", 0.25),
            major_segments=48,
            minor_segments=16,
        )
        obj = bpy.context.object
    elif kind == "text":
        bpy.ops.object.text_add()
        obj = bpy.context.object
        obj.data.body = item["text"]
        obj.data.size = item.get("textSize", 0.5)
        obj.data.extrude = 0.01
    elif kind == "particles":
        obj = _particle_object(item)
    elif kind == "model":
        obj = _import_model(item, assets)
    else:
        raise ValueError(f"Object type '{kind}' must be built by its dedicated scene builder")

    obj.name = item["id"]
    obj.location = item.get("position", [0, 0, 0])
    obj.rotation_euler.rotate_axis("X", item.get("rotation", [0, 0, 0])[0])
    obj.rotation_euler.rotate_axis("Y", item.get("rotation", [0, 0, 0])[1])
    obj.rotation_euler.rotate_axis("Z", item.get("rotation", [0, 0, 0])[2])
    obj.scale = tuple(
        base * extra
        for base, extra in zip(obj.scale, item.get("scale", [1, 1, 1]), strict=True)
    )
    material_spec = item.get("material")
    if kind == "model" and material_spec:
        material = _material(material_spec, assets)
        for child in obj.children_recursive:
            if child.type == "MESH":
                child.data.materials.clear()
                child.data.materials.append(material)
    elif kind == "model":
        material = None
    else:
        material = _material(material_spec or default_material, assets)
    if material and obj.type == "FONT":
        obj.data.materials.append(material)
    elif material and obj.type == "MESH":
        obj.data.materials.append(material)
        if hasattr(obj, "visible_shadow"):
            obj.visible_shadow = item.get("castShadow", True)
        if kind in {"sphere", "particles", "torus"}:
            for polygon in obj.data.polygons:
                polygon.use_smooth = True
    return obj


def _import_model(item, assets):
    asset_id = item["modelAsset"]
    asset_path = assets.get(asset_id)
    if not asset_path:
        raise FileNotFoundError(f"Model asset '{asset_id}' is missing")
    path = Path(asset_path)
    if not path.is_file():
        raise FileNotFoundError(f"Model asset '{asset_id}' is missing: {path}")
    before = set(bpy.context.scene.objects)
    suffix = path.suffix.lower()
    if suffix in {".glb", ".gltf"}:
        bpy.ops.import_scene.gltf(filepath=str(path))
    elif suffix == ".fbx":
        bpy.ops.import_scene.fbx(filepath=str(path))
    elif suffix == ".obj":
        if hasattr(bpy.ops.wm, "obj_import"):
            bpy.ops.wm.obj_import(filepath=str(path))
        else:
            bpy.ops.import_scene.obj(filepath=str(path))
    else:
        raise ValueError(f"Unsupported model asset extension: {suffix}")
    imported = [obj for obj in bpy.context.scene.objects if obj not in before]
    if not imported:
        raise ValueError(f"Model importer produced no objects for asset '{asset_id}'")
    root = bpy.data.objects.new(item["id"], None)
    bpy.context.collection.objects.link(root)
    for obj in imported:
        world_matrix = obj.matrix_world.copy()
        obj.parent = root
        obj.matrix_world = world_matrix
    return root


def _instance_object(item, source):
    if source.type != "MESH":
        raise ValueError(f"Instance source '{source.name}' must be a mesh")
    spacing = item.get("instanceSpacing", [1, 0, 0])
    vertices = [
        (spacing[0] * index, spacing[1] * index, spacing[2] * index)
        for index in range(item.get("instanceCount", 10))
    ]
    mesh = bpy.data.meshes.new(f"{item['id']}Points")
    mesh.from_pydata(vertices, [], [])
    mesh.update()
    obj = bpy.data.objects.new(item["id"], mesh)
    bpy.context.collection.objects.link(obj)
    group = bpy.data.node_groups.new(f"{item['id']}Instances", "GeometryNodeTree")
    if hasattr(group, "interface"):
        group.interface.new_socket(
            name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"
        )
        group.interface.new_socket(
            name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
        )
        source_socket = group.interface.new_socket(
            name="Source", in_out="INPUT", socket_type="NodeSocketObject"
        )
    else:
        group.inputs.new("NodeSocketGeometry", "Geometry")
        group.outputs.new("NodeSocketGeometry", "Geometry")
        source_socket = group.inputs.new("NodeSocketObject", "Source")
    input_node = group.nodes.new("NodeGroupInput")
    output_node = group.nodes.new("NodeGroupOutput")
    info = group.nodes.new("GeometryNodeObjectInfo")
    info.transform_space = "ORIGINAL"
    object_input = info.inputs.get("Object")
    if object_input:
        object_input.default_value = source
    as_instance = info.inputs.get("As Instance")
    if as_instance:
        as_instance.default_value = True
    instance = group.nodes.new("GeometryNodeInstanceOnPoints")
    group.links.new(input_node.outputs["Geometry"], instance.inputs["Points"])
    group.links.new(info.outputs["Geometry"], instance.inputs["Instance"])
    group.links.new(instance.outputs["Instances"], output_node.inputs["Geometry"])
    modifier = obj.modifiers.new("Aevora Geometry Nodes Instances", "NODES")
    modifier.node_group = group
    source_socket_id = getattr(source_socket, "identifier", None)
    if source_socket_id:
        try:
            modifier[source_socket_id] = source
        except TypeError:
            pass
    return obj


def _particle_object(item):
    count = item.get("particleCount", 100)
    if count > 5000:
        raise ValueError("Blender particleCount cannot exceed 5000")
    randomizer = random.Random(f"{item['id']}:{count}")
    radius = item.get("radius", 1) * 0.025
    spread = item.get("spread", 5)
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=1, radius=radius)
    template_vertices = [vertex.co.copy() for vertex in bm.verts]
    template_faces = [[vertex.index for vertex in face.verts] for face in bm.faces]
    bm.free()
    vertices = []
    faces = []
    for index in range(count):
        center = Vector(
            (
                randomizer.uniform(-spread, spread),
                randomizer.uniform(-spread, spread),
                randomizer.uniform(-spread, spread),
            )
        )
        base = index * len(template_vertices)
        vertices.extend(tuple(center + vertex) for vertex in template_vertices)
        faces.extend([base + vertex for vertex in face] for face in template_faces)
    mesh = bpy.data.meshes.new(f"{item['id']}Mesh")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(item["id"], mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def _look_at(obj, target):
    direction = Vector(target) - obj.location
    obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def _configure_render(scene, scene_doc):
    engines = scene.render.bl_rna.properties["engine"].enum_items
    available_engines = {engine.identifier for engine in engines}
    if "BLENDER_EEVEE_NEXT" in available_engines:
        scene.render.engine = "BLENDER_EEVEE_NEXT"
    elif "BLENDER_EEVEE" in available_engines:
        scene.render.engine = "BLENDER_EEVEE"
    else:
        raise RuntimeError("This Blender installation does not provide an Eevee renderer")
    settings = scene_doc.get("renderSettings", {})
    scene.render.resolution_x = scene_doc["resolution"]["width"]
    scene.render.resolution_y = scene_doc["resolution"]["height"]
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.film_transparent = False
    scene.render.image_settings.color_depth = "8"
    scene.render.image_settings.compression = 15
    scene.render.fps = scene_doc["fps"]
    scene.render.fps_base = 1
    scene.render.use_file_extension = True
    scene.view_settings.view_transform = "Standard"
    scene.render.use_motion_blur = settings.get("motionBlur", False)
    samples = settings.get("samples", 64)
    quality = settings.get("quality", "standard")
    if quality == "preview":
        samples = max(8, samples // 4)
    elif quality == "high":
        samples = min(512, samples * 2)
    eevee = getattr(scene, "eevee", None)
    if eevee:
        for property_name in ("taa_render_samples", "taa_samples"):
            if hasattr(eevee, property_name):
                setattr(eevee, property_name, samples)
                break
        if hasattr(eevee, "use_shadow_high_bitdepth"):
            eevee.use_shadow_high_bitdepth = settings.get("shadowQuality") == "high"
    if settings.get("shadowQuality", "medium") == "low":
        for obj in scene.objects:
            if obj.type == "LIGHT" and hasattr(obj.data, "use_shadow"):
                obj.data.use_shadow = False


def _add_light(scene, light_spec):
    light_type = {"directional": "SUN", "point": "POINT", "spot": "SPOT"}[
        light_spec["type"]
    ]
    data = bpy.data.lights.new("AevoraLight", light_type)
    data.energy = light_spec.get("intensity", 1) * (1000 if light_type == "SUN" else 100)
    data.color = _rgb(light_spec.get("color", "#ffffff"))
    data.use_shadow = light_spec.get("castShadow", False)
    if light_type == "SPOT":
        data.spot_size = light_spec.get("angle", 0.8) * 2
        data.spot_blend = 0.2
    if light_type == "POINT":
        data.shadow_soft_size = 0.15
    obj = bpy.data.objects.new("AevoraLight", data)
    scene.collection.objects.link(obj)
    obj.location = light_spec.get("position", [0, 5, 5])
    if light_type in {"SUN", "SPOT"}:
        _look_at(obj, light_spec.get("target", [0, 0, 0]))


def _add_area_light(scene, name, location, energy, color, target=(0, 0, 0), size=5):
    data = bpy.data.lights.new(name, "AREA")
    data.energy = energy
    data.color = _rgb(color)
    data.shape = "DISK"
    data.size = size
    data.use_shadow = True
    obj = bpy.data.objects.new(name, data)
    scene.collection.objects.link(obj)
    obj.location = location
    _look_at(obj, target)


def _add_lighting_preset(scene, preset):
    if preset == "three_point":
        _add_area_light(scene, "Aevora Key", (5, -5, 7), 850, "#fff0dc")
        _add_area_light(scene, "Aevora Fill", (-5, -2, 3), 350, "#c7ddff", size=6)
        _add_area_light(scene, "Aevora Rim", (1, 5, 6), 1000, "#8bd5ff", size=3)
    elif preset == "underwater":
        _add_area_light(scene, "Aevora Underwater Key", (2, -4, 8), 900, "#69c9ff")
        _add_area_light(scene, "Aevora Underwater Fill", (-5, 1, 3), 400, "#136db0", size=7)
        _add_area_light(scene, "Aevora Underwater Rim", (0, 5, 5), 650, "#37d5dc", size=4)
    else:
        _add_area_light(scene, "Aevora Soft Key", (4, -4, 6), 700, "#fff1df")
        _add_area_light(scene, "Aevora Soft Fill", (-4, -1, 2), 280, "#c8ddff", size=6)
        _add_area_light(scene, "Aevora Soft Rim", (0, 4, 5), 650, "#b3d9ff", size=3)


def _add_volume(scene, environment):
    density = environment.get("volumetricDensity", 0)
    if density <= 0:
        return
    bpy.ops.mesh.primitive_cube_add(size=40)
    volume = bpy.context.object
    volume.name = "AevoraAtmosphere"
    material = bpy.data.materials.new("AevoraAtmosphere")
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    output = nodes.get("Material Output")
    principled_volume = nodes.new("ShaderNodeVolumePrincipled")
    principled_volume.inputs["Density"].default_value = density
    fog_color = environment.get("fogColor")
    if fog_color:
        principled_volume.inputs["Color"].default_value = (*_rgb(fog_color), 1)
    links.new(principled_volume.outputs["Volume"], output.inputs["Volume"])
    volume.data.materials.append(material)


def _setup(scene_doc, assets):
    scene = bpy.context.scene
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    _configure_render(scene, scene_doc)
    scene.camera = None

    world = bpy.data.worlds.new("AevoraWorld")
    scene.world = world
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    style = scene_doc.get("style", {})
    background_spec = style.get("background", "#101522")
    ambient = next((light for light in scene_doc.get("lights", []) if light["type"] == "ambient"), None)
    background.inputs["Color"].default_value = (*_rgb(ambient["color"]), 1) if ambient else (*_rgb(background_spec), 1)
    background.inputs["Strength"].default_value = ambient.get("intensity", 1) if ambient else 0.5

    camera_spec = scene_doc.get("camera", {})
    bpy.ops.object.camera_add(location=camera_spec.get("position", [0, 0, 10]))
    camera = bpy.context.object
    camera.name = "AevoraCamera"
    camera.data.sensor_fit = "VERTICAL"
    camera.data.sensor_height = 24
    camera.data.lens = camera_spec.get("focalLength") or (
        24 / (2 * math.tan(math.radians(camera_spec.get("fov", 45)) / 2))
    )
    camera.data.clip_start = camera_spec.get("near", 0.1)
    camera.data.clip_end = camera_spec.get("far", 1000)
    _look_at(camera, camera_spec.get("lookAt", [0, 0, 0]))
    scene.camera = camera

    light_specs = scene_doc.get("lights", [])
    for light_spec in light_specs:
        if light_spec["type"] == "ambient":
            continue
        _add_light(scene, light_spec)
    if not any(light["type"] != "ambient" for light in light_specs):
        preset = style.get("lightingPreset", "soft_cinematic")
        if preset != "custom":
            _add_lighting_preset(scene, preset)

    default_material = style.get("defaultMaterial", {})
    object_specs = scene_doc.get("objects", [])
    objects = {}
    for item in object_specs:
        if item["type"] != "instances":
            objects[item["id"]] = _new_object(item, default_material, assets)
    for item in object_specs:
        if item["type"] == "instances":
            objects[item["id"]] = _instance_object(item, objects[item["instanceOf"]])
    target_id = camera_spec.get("trackTarget")
    if target_id:
        target = objects[target_id]
        constraint = camera.constraints.new("TRACK_TO")
        constraint.target = target
        constraint.track_axis = "TRACK_NEGATIVE_Z"
        constraint.up_axis = "UP_Y"
    if scene_doc.get("renderSettings", {}).get("shadowQuality") == "low":
        for obj in scene.objects:
            if obj.type == "LIGHT" and hasattr(obj.data, "use_shadow"):
                obj.data.use_shadow = False
    _add_volume(scene, scene_doc.get("environment", {}))
    return scene, camera, objects


def _setup_blend_file(scene_doc, blend_file):
    if bpy.data.filepath != blend_file:
        raise ValueError(
            "The Blender MCP renderer requires the referenced .blend file to be open in Blender"
        )
    scene = bpy.context.scene
    if scene.camera is None:
        raise ValueError("The Blender project must contain an active camera")
    _configure_render(scene, scene_doc)
    return scene, scene.camera, {}


def _ease(value, kind):
    if kind == "ease-in":
        return value * value
    if kind == "ease-out":
        return 1 - (1 - value) * (1 - value)
    if kind == "ease-in-out":
        return 3 * value * value - 2 * value * value * value
    return value


def _animate(scene_doc, camera, objects, seconds):
    for animation in scene_doc.get("animations", []):
        start, end = animation["start"], animation["end"]
        progress = max(0, min(1, (seconds - start) / (end - start)))
        progress = _ease(progress, animation.get("easing", "linear"))
        first, last = animation["from"], animation["to"]
        if isinstance(first, list):
            value = [a + (b - a) * progress for a, b in zip(first, last, strict=True)]
        elif isinstance(first, str):
            start_rgb = [int(first[index : index + 2], 16) for index in (1, 3, 5)]
            end_rgb = [int(last[index : index + 2], 16) for index in (1, 3, 5)]
            value = "#" + "".join(
                f"{round(a + (b - a) * progress):02x}"
                for a, b in zip(start_rgb, end_rgb, strict=True)
            )
        else:
            value = first + (last - first) * progress
        target = camera if animation["target"] == "camera" else objects[animation["target"]]
        prop = animation["property"]
        if prop == "camera.position":
            target.location = value
        elif prop == "camera.lookAt":
            _look_at(target, value)
        elif prop == "camera.fov":
            target.data.lens = 24 / (2 * math.tan(math.radians(value) / 2))
        elif prop == "camera.focalLength":
            target.data.lens = value
        elif prop in {"position", "rotation", "scale"}:
            blender_property = {
                "position": "location",
                "rotation": "rotation_euler",
                "scale": "scale",
            }[prop]
            setattr(target, blender_property, value)
        elif prop == "opacity":
            for material in target.data.materials:
                material.diffuse_color[3] = value
                shader = material.node_tree.nodes.get("Principled BSDF")
                if shader and shader.inputs.get("Alpha"):
                    shader.inputs["Alpha"].default_value = value
                if hasattr(material, "surface_render_method"):
                    material.surface_render_method = "DITHERED"
        elif prop.startswith("material."):
            for material in target.data.materials:
                shader = material.node_tree.nodes.get("Principled BSDF")
                if prop == "material.color" and isinstance(value, str) and shader:
                    color = (*_rgb(value), material.diffuse_color[3])
                    material.diffuse_color = color
                    if material.get("aevora_material_type") == "basic":
                        emission_input = (
                            shader.inputs.get("Emission Color") or shader.inputs.get("Emission")
                        )
                        if emission_input:
                            emission_input.default_value = (*_rgb(value), 1)
                    else:
                        shader.inputs["Base Color"].default_value = color
                elif prop == "material.color" and isinstance(value, str) and (
                    material.get("aevora_material_preset") == "toon"
                ):
                    color = (*_rgb(value), material.diffuse_color[3])
                    material.diffuse_color = color
                    diffuse = next(
                        (node for node in material.node_tree.nodes if node.type == "BSDF_DIFFUSE"),
                        None,
                    )
                    ramp = next(
                        (node for node in material.node_tree.nodes if node.type == "VALTORGB"),
                        None,
                    )
                    if diffuse:
                        diffuse.inputs["Color"].default_value = color
                    if ramp:
                        bands = len(ramp.color_ramp.elements)
                        for index, element in enumerate(ramp.color_ramp.elements):
                            factor = (
                                0.12
                                if index == 0
                                else 1
                                if index == bands - 1
                                else 0.25 + 0.75 * index / (bands - 1)
                            )
                            element.color = tuple(channel * factor for channel in color[:3]) + (1,)
                elif prop == "material.roughness" and shader:
                    shader.inputs["Roughness"].default_value = value
                elif prop == "material.metalness" and shader:
                    shader.inputs["Metallic"].default_value = value
                elif prop == "material.emissiveIntensity" and shader:
                    strength = shader.inputs.get("Emission Strength")
                    if strength:
                        strength.default_value = value


def render_scene_request(request, preserve_scene=False, on_frame=None):
    scene_doc = request["scene"]
    blend_file = request.get("blendFile")
    frames = request["frames"]
    output_paths = request["outputPaths"]
    if len(frames) != len(output_paths):
        raise ValueError("Frame indices and output paths must have equal length")

    window = bpy.context.window
    original_scene = bpy.context.scene
    temporary_scene = None
    original_frame = None
    original_settings = None
    try:
        if blend_file:
            scene = bpy.context.scene
            original_frame = scene.frame_current
            render_attributes = (
                "resolution_x",
                "resolution_y",
                "resolution_percentage",
                "engine",
                "fps",
                "fps_base",
                "film_transparent",
                "use_file_extension",
                "use_motion_blur",
                "filepath",
            )
            original_settings = {
                name: getattr(scene.render, name)
                for name in render_attributes
                if hasattr(scene.render, name)
            }
            image_attributes = ("file_format", "color_mode", "color_depth", "compression")
            original_settings["image_settings"] = {
                name: getattr(scene.render.image_settings, name)
                for name in image_attributes
                if hasattr(scene.render.image_settings, name)
            }
            original_settings["view_transform"] = scene.view_settings.view_transform
            eevee = getattr(scene, "eevee", None)
            if eevee:
                original_settings["eevee_samples"] = {
                    name: getattr(eevee, name)
                    for name in ("taa_render_samples", "taa_samples")
                    if hasattr(eevee, name)
                }
            scene, camera, objects = _setup_blend_file(scene_doc, blend_file)
        else:
            if preserve_scene:
                if window is None:
                    raise RuntimeError("Blender MCP rendering requires an active Blender window")
                temporary_scene = bpy.data.scenes.new("Aevora MCP Render")
                window.scene = temporary_scene
            scene, camera, objects = _setup(scene_doc, request.get("assets", {}))

        for frame_index, output_path in zip(frames, output_paths, strict=True):
            frame_number = scene.frame_start + frame_index if blend_file else frame_index
            scene.frame_set(frame_number)
            if not blend_file:
                _animate(scene_doc, camera, objects, frame_index / scene_doc["fps"])
            scene.render.filepath = output_path
            bpy.ops.render.render(write_still=True)
            if on_frame:
                on_frame(frame_index, output_path)
    finally:
        if temporary_scene:
            window.scene = original_scene
            for obj in list(temporary_scene.objects):
                bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.scenes.remove(temporary_scene)
        if original_settings:
            scene = bpy.context.scene
            image_settings = original_settings.pop("image_settings")
            view_transform = original_settings.pop("view_transform")
            eevee_samples = original_settings.pop("eevee_samples", None)
            for name, value in original_settings.items():
                setattr(scene.render, name, value)
            for name, value in image_settings.items():
                setattr(scene.render.image_settings, name, value)
            scene.view_settings.view_transform = view_transform
            eevee = getattr(scene, "eevee", None)
            if eevee and eevee_samples:
                for name, value in eevee_samples.items():
                    setattr(eevee, name, value)
            scene.frame_set(original_frame)
