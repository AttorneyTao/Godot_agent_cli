@tool
extends RefCounted
## JSON codec shared by the offline worker and the optional editor plugin.
var problem := ""


func fail(message: String):
	if problem == "":
		problem = message
	return null


func property(obj: Object, key: String):
	for prop in obj.get_property_list():
		if prop.name != key:
			continue
		# Some editor-facing transforms serialize into other backing fields.
		if obj is Control and key in ["position", "size", "rotation_degrees"]:
			return prop
		if (
			(obj is Node2D or obj is Node3D)
			and key in ["position", "rotation", "rotation_degrees", "scale"]
		):
			return prop
		if prop.usage & PROPERTY_USAGE_STORAGE:
			return prop
	return null


func encode(value, depth := 0):
	if depth > 4:
		return "<depth>"
	match typeof(value):
		TYPE_NIL, TYPE_BOOL, TYPE_INT, TYPE_FLOAT, TYPE_STRING:
			return value
		TYPE_NODE_PATH, TYPE_STRING_NAME:
			return str(value)
		TYPE_VECTOR2, TYPE_VECTOR2I:
			return [value.x, value.y]
		TYPE_VECTOR3, TYPE_VECTOR3I:
			return [value.x, value.y, value.z]
		TYPE_VECTOR4, TYPE_VECTOR4I:
			return [value.x, value.y, value.z, value.w]
		TYPE_COLOR:
			return "#" + value.to_html()
		TYPE_RECT2, TYPE_RECT2I:
			return [value.position.x, value.position.y, value.size.x, value.size.y]
		TYPE_OBJECT:
			if value is Resource:
				if value.resource_path != "" and not "::" in value.resource_path:
					return {"$res": value.resource_path}
				return {"$type": value.get_class()}
			if value is Node:
				return {"$node": str(value.name)}
			return str(value)
		TYPE_DICTIONARY:
			var out = {}
			for k in value:
				if out.size() == 32:
					out["..."] = value.size()
					break
				out[str(k)] = encode(value[k], depth + 1)
			return out
		_:
			if value is Array or type_string(typeof(value)).ends_with("Array"):
				var out = []
				for i in mini(32, value.size()):
					out.append(encode(value[i], depth + 1))
				if value.size() > 32:
					out.append({"total": value.size()})
				return out
			return str(value)


func numbers(a, size: int) -> bool:
	if not a is Array or a.size() != size:
		return false
	for x in a:
		if not (x is int or x is float):
			return false
	return true


func decode(raw, prop: Dictionary):
	var kind = prop.type
	if kind in [TYPE_VECTOR2I, TYPE_VECTOR3I, TYPE_VECTOR4I, TYPE_RECT2I] and raw is Array:
		for n in raw:
			if not (n is int or (n is float and n == floor(n))):
				return fail("Expected integer components for " + str(prop.name))
	if raw == null and kind in [TYPE_OBJECT, TYPE_NIL]:
		return null
	if kind == TYPE_NIL or typeof(raw) == kind and kind != TYPE_OBJECT:
		return raw
	match kind:
		TYPE_INT:
			if raw is float and raw == floor(raw):
				return int(raw)
		TYPE_FLOAT:
			if raw is int:
				return float(raw)
		TYPE_STRING_NAME:
			if raw is String:
				return StringName(raw)
		TYPE_NODE_PATH:
			if raw is String:
				return NodePath(raw)
		TYPE_VECTOR2, TYPE_VECTOR2I:
			if numbers(raw, 2):
				return Vector2(raw[0], raw[1]) if kind == TYPE_VECTOR2 else Vector2i(raw[0], raw[1])
		TYPE_VECTOR3, TYPE_VECTOR3I:
			if numbers(raw, 3):
				return (
					Vector3(raw[0], raw[1], raw[2])
					if kind == TYPE_VECTOR3
					else Vector3i(raw[0], raw[1], raw[2])
				)
		TYPE_VECTOR4, TYPE_VECTOR4I:
			if numbers(raw, 4):
				return (
					Vector4(raw[0], raw[1], raw[2], raw[3])
					if kind == TYPE_VECTOR4
					else Vector4i(raw[0], raw[1], raw[2], raw[3])
				)
		TYPE_RECT2, TYPE_RECT2I:
			if numbers(raw, 4):
				return (
					Rect2(raw[0], raw[1], raw[2], raw[3])
					if kind == TYPE_RECT2
					else Rect2i(raw[0], raw[1], raw[2], raw[3])
				)
		TYPE_COLOR:
			if raw is String and Color.html_is_valid(raw):
				return Color.html(raw)
			if numbers(raw, 4):
				return Color(raw[0], raw[1], raw[2], raw[3])
		TYPE_PACKED_STRING_ARRAY:
			if raw is Array:
				return PackedStringArray(raw)
		TYPE_OBJECT:
			if raw is Dictionary:
				var obj
				if raw.has("$res"):
					var path = raw["$res"]
					if (
						not path is String
						or not path.begins_with("res://")
						or ".." in path.split("/")
					):
						return fail("Expected a res:// resource reference")
					if not ResourceLoader.exists(path):
						return fail("Missing resource: " + path + " (try import)")
					obj = load(path)
				elif raw.has("$type"):
					obj = resource(raw["$type"], raw.get("props", {}))
				if not obj is Resource:
					return fail("Expected a resource for " + str(prop.name))
				var allowed = str(prop.hint_string)
				if allowed != "" and prop.hint == PROPERTY_HINT_RESOURCE_TYPE:
					var valid = false
					for cls in allowed.split(","):
						if obj.is_class(cls.strip_edges()):
							valid = true
					if not valid:
						return fail("Expected " + allowed + " for " + str(prop.name))
				return obj
	return fail("Expected " + type_string(kind) + " for " + str(prop.name))


func resource(kind, props):
	if (
		not kind is String
		or not ClassDB.is_parent_class(kind, "Resource")
		or not ClassDB.can_instantiate(kind)
	):
		return fail("Unknown or abstract resource type: " + str(kind))
	var obj = ClassDB.instantiate(kind)
	assign(obj, props)
	return obj


func assign(obj, props):
	if not props is Dictionary:
		return fail("props must be an object")
	# Attach a script before looking up its exported properties.
	var keys = props.keys()
	if "script" in keys:
		keys.erase("script")
		keys.push_front("script")
	for key in keys:
		var prop = property(obj, key)
		if not prop:
			return fail("Unknown or non-stored property: " + key)
		var value = decode(props[key], prop)
		if problem:
			return
		if key == "script" and value != null:
			if not value is Script or not obj.is_class(value.get_instance_base_type()):
				return fail("Script base class mismatch")
		obj.set(key, value)
		if key == "script" and value != obj.get_script():
			return fail("Cannot attach script")


func lookup(scene, path):
	if (
		not path is String
		or path == ""
		or path.begins_with("/")
		or ".." in path.split("/")
		or ":" in path
	):
		return fail("Expected a relative node path, use . for root")
	var node = scene.get_node_or_null(NodePath(path))
	if not node:
		return fail("Unknown node: " + path)
	return node


func collect(scene, job, node, rows, depth):
	var row = {"path": str(scene.get_path_to(node)), "type": node.get_class()}
	if node != scene and node.scene_file_path:
		row.instance = node.scene_file_path
	if node.get_script():
		row.script = node.get_script().resource_path
	if job.props:
		for key in job.props:
			if property(node, key) or (job.get("live", false) and key in node):
				if not row.has("values"):
					row.values = {}
				row.values[key] = encode(node.get(key))
	rows.append(row)
	if depth < job.depth:
		for child in node.get_children():
			collect(scene, job, child, rows, depth + 1)


func inspect_tree(scene, job):
	if not scene:
		return fail("No current scene")
	var start = lookup(scene, job.at)
	if not start:
		return
	var rows = []
	collect(scene, job, start, rows, 0)
	var end = int(job.offset + job.limit)
	var out = {"items": rows.slice(int(job.offset), end), "total": rows.size()}
	if end < rows.size():
		out.next = end
	return out
