extends SceneTree
# One isolated Godot process for a whole transaction. Never save to the original file.
var job: Dictionary
var codec
var scene: Node
var base: PackedScene


func _initialize():
	var args = OS.get_cmdline_user_args()
	job = JSON.parse_string(FileAccess.get_file_as_string(args[0]))
	codec = load(get_script().resource_path.get_base_dir() + "/values.gd").new()
	call_deferred("process_job")


func process_job():
	var result = dispatch()
	if codec.problem:
		result = {"error": codec.problem}
	if is_instance_valid(scene):
		scene.free()
	var file = FileAccess.open(job.reply, FileAccess.WRITE)
	file.store_string(JSON.stringify(result))
	file.close()
	quit()


func page(rows: Array) -> Dictionary:
	var end = int(job.offset + job.limit)
	var out = {"items": rows.slice(int(job.offset), end), "total": rows.size()}
	if end < rows.size():
		out.next = end
	return out


func dispatch():
	match job.action:
		"atlas", "imports":
			var worker = load(get_script().resource_path.get_base_dir() + "/images.gd").new()
			return worker.analyze(job, codec)
		"actions":
			var actions = []
			for name in InputMap.get_actions():
				if str(name).findn(job.search) >= 0:
					actions.append(str(name))
			actions.sort()
			return page(actions)
		"api":
			return api()
		"deps":
			return page(Array(ResourceLoader.get_dependencies(job.file)))
		"diff":
			return compare()
		"frames":
			return frames()
		"resource_new", "resource_get", "resource_set":
			return resource()
	if job.action == "scene_new":
		scene = make_node(job.kind, job.name)
		if not scene:
			return
	else:
		var resource_file = load(job.file)
		if not resource_file is PackedScene:
			return codec.fail("Expected PackedScene")
		base = resource_file
		if job.action == "apply" and base.get_state().get_node_instance(0) != null:
			return codec.fail("Inherited scene roots are read-only")
		scene = base.instantiate(PackedScene.GEN_EDIT_STATE_MAIN)
		if not scene:
			return codec.fail("Unable to instantiate scene")
	if job.action == "inspect":
		return codec.inspect_tree(scene, job)
	if job.action == "get":
		var node = codec.lookup(scene, job.at)
		if node:
			return read_props(node)
		return
	for i in job.ops.size():
		edit(job.ops[i])
		if codec.problem:
			codec.problem = "ops[%d]: " % i + codec.problem
			return
	var packed = PackedScene.new()
	if packed.pack(scene) != OK:
		return codec.fail("Cannot pack scene")
	if not save_verified(packed):
		return
	return {"nodes": packed.get_state().get_node_count(), "operations": job.ops.size()}


func save_verified(obj: Resource) -> bool:
	var code = ResourceSaver.save(obj, job.output)
	if code != OK:
		codec.fail(error_string(code))
		return false
	var copy = ResourceLoader.load(job.output, "", ResourceLoader.CACHE_MODE_IGNORE)
	if not copy or copy.get_class() != obj.get_class():
		codec.fail("Staged resource did not reload")
		return false
	if obj is PackedScene:
		var instance = copy.instantiate()
		if not instance:
			codec.fail("Staged scene did not instantiate")
			return false
		var same = (
			instance.name == scene.name
			and copy.get_state().get_node_count() == obj.get_state().get_node_count()
		)
		instance.free()
		if not same:
			codec.fail("Scene changed during serialization")
			return false
	return true


func resource():
	var obj
	if job.action == "resource_new":
		obj = codec.resource(job.kind, job.props)
	else:
		obj = load(job.file)
		if not obj or obj is PackedScene:
			return codec.fail("Expected a non-scene resource")
		if job.action == "resource_get":
			return read_props(obj)
		codec.assign(obj, job.props)
	if codec.problem or not save_verified(obj):
		return
	return {"type": obj.get_class(), "properties": job.props.keys()}


func read_props(obj):
	if not job.props:
		var rows = []
		for p in obj.get_property_list():
			if not str(p.name).begins_with("_") and codec.property(obj, p.name):
				rows.append([p.name, type_string(p.type)])
		var out = page(rows)
		out.type = obj.get_class()
		return out
	var values = {}
	for key in job.props:
		if not codec.property(obj, key):
			return codec.fail("Unknown or non-stored property: " + key)
		values[key] = codec.encode(obj.get(key))
	return {"type": obj.get_class(), "values": values}


func api():
	if not ClassDB.class_exists(job.kind):
		return codec.fail("Unknown class: " + job.kind)
	var rows = []
	var mode = job.member
	var members
	if mode == "properties":
		members = ClassDB.class_get_property_list(job.kind, job.own)
	elif mode == "signals":
		members = ClassDB.class_get_signal_list(job.kind, job.own)
	else:
		members = ClassDB.class_get_method_list(job.kind, job.own)
	for p in members:
		if str(p.name).findn(job.search) < 0:
			continue
		if mode == "properties":
			if p.usage & (PROPERTY_USAGE_GROUP | PROPERTY_USAGE_CATEGORY | PROPERTY_USAGE_SUBGROUP):
				continue
			rows.append([p.name, type_string(p.type)])
		else:
			var args = []
			for a in p.args:
				args.append(str(a.name) + ":" + type_string(a.type))
			rows.append(
				(
					str(p.name)
					+ "("
					+ ",".join(args)
					+ ")"
					+ (" -> " + type_string(p.return.type) if p.has("return") else "")
				)
			)
	var out = page(rows)
	out.parent = ClassDB.get_parent_class(job.kind)
	return out


func valid_name(label):
	return (
		label is String
		and label.strip_edges() != ""
		and label.validate_node_name() == label
		and label == label.strip_edges()
	)


func make_node(kind, label):
	if (
		not kind is String
		or not ClassDB.is_parent_class(kind, "Node")
		or not ClassDB.can_instantiate(kind)
	):
		return codec.fail("Expected a concrete Node class: " + str(kind))
	if not valid_name(label):
		return codec.fail("Invalid node name: " + str(label))
	var node = ClassDB.instantiate(kind)
	node.name = label
	return node


func edit(op):
	if not op is Dictionary:
		return codec.fail("Expected an operation object")
	var action = op.get("op", "")
	if action in ["add", "instance"]:
		var parent = codec.lookup(scene, op.get("parent", "."))
		if not parent:
			return
		if parent != scene and (parent.owner != scene or parent.scene_file_path):
			return codec.fail("Edit the source scene of this instance")
		var label = op.get("name", "")
		if not valid_name(label):
			return codec.fail("Invalid node name")
		if parent.has_node(NodePath(label)):
			return codec.fail("Node exists: " + label)
		var child
		if action == "add":
			child = make_node(op.get("type", ""), label)
		else:
			var path = op.get("scene", "")
			if path == job.file:
				return codec.fail("Cannot instance a scene in itself")
			var src = load(path)
			if not src is PackedScene:
				return codec.fail("Expected PackedScene")
			child = src.instantiate(PackedScene.GEN_EDIT_STATE_INSTANCE)
			if child:
				# A nested instance of the destination would make the saved file recursive.
				for nested in child.find_children("*", "", true, false):
					if nested.scene_file_path == job.file:
						child.free()
						return codec.fail("Circular scene instance: " + path)
				child.name = label
		if not child:
			return codec.fail("Cannot create child")
		parent.add_child(child)
		child.owner = scene
		codec.assign(child, op.get("props", {}))
		return
	var node = codec.lookup(scene, op.get("path", ""))
	if not node:
		return
	if node != scene and node.owner != scene:
		return codec.fail("Instance internals are read-only")
	match action:
		"set":
			if not op.get("props"):
				return codec.fail("Missing properties")
			codec.assign(node, op.props)
		"remove":
			if node == scene:
				return codec.fail("Cannot remove root")
			node.free()
		"rename":
			var label = op.get("name", "")
			if not valid_name(label):
				return codec.fail("Invalid name")
			if node != scene and node.get_parent().has_node(NodePath(label)):
				return codec.fail("Node exists")
			node.name = label
		_:
			codec.fail("Unknown operation: " + str(action))


func frames():
	var tex = load(job.sheet)
	if not tex is Texture2D:
		return codec.fail("Import a Texture2D first")
	var cells = []
	var pivot = Vector2i.ZERO
	var extent = Vector2i.ZERO
	if job.has("regions"):
		for cell in job.regions:
			var r = cell.rect
			var rect = Rect2i(r[0], r[1], r[2], r[3])
			if not Rect2i(Vector2i.ZERO, tex.get_size()).encloses(rect):
				return codec.fail("Atlas region outside texture")
			var pt = Vector2i.ZERO
			if job.anchor:
				pt = Vector2i(
					rect.size.x / 2,
					rect.size.y if job.anchor == "bottom-center" else rect.size.y / 2
				)
				if job.anchor == "custom":
					pt = Vector2i(cell.anchor[0], cell.anchor[1]) - rect.position
				pivot = pivot.max(pt)
				extent = extent.max(rect.size - pt)
			cells.append([rect, pt])
	else:
		var cols = int(job.grid[0])
		var rows = int(job.grid[1])
		if tex.get_width() % cols or tex.get_height() % rows:
			return codec.fail("Sheet does not divide evenly")
		var size = Vector2i(tex.get_width() / cols, tex.get_height() / rows)
		for i in cols * rows:
			cells.append([Rect2i(Vector2i(i % cols, i / cols) * size, size), Vector2i.ZERO])
	var sf = SpriteFrames.new()
	sf.remove_animation("default")
	var counts = {}
	for label in job.clips:
		var spec = job.clips[label]
		sf.add_animation(label)
		sf.set_animation_speed(label, spec.get("fps", 12))
		sf.set_animation_loop(label, spec.get("loop", true))
		for frame in spec.frames:
			var index = int(frame)
			var part = AtlasTexture.new()
			part.atlas = tex
			part.region = cells[index][0]
			if pivot != Vector2i.ZERO or extent != Vector2i.ZERO:
				part.margin = Rect2i(pivot - cells[index][1], pivot + extent - cells[index][0].size)
			sf.add_frame(label, part)
		counts[label] = sf.get_frame_count(label)
	if save_verified(sf):
		return {"animations": counts}


func compare():
	var a = Image.load_from_file(job.a)
	var b = Image.load_from_file(job.b)
	if not a or not b or a.get_size() != b.get_size():
		return codec.fail("Need two images of the same size")
	var tiles = {}
	var diff = (
		Image.create(a.get_width(), a.get_height(), false, Image.FORMAT_RGBA8)
		if job.image
		else null
	)
	var different = 0
	var peak = 0.0
	for y in a.get_height():
		for x in a.get_width():
			var c = a.get_pixel(x, y) - b.get_pixel(x, y)
			var d = maxf(maxf(absf(c.r), absf(c.g)), maxf(absf(c.b), absf(c.a)))
			if d > job.tolerance:
				different += 1
				if diff:
					diff.set_pixel(x, y, Color(1, 0.15, 0.08))
				if job.regions:
					var tile = Vector2i(x / 16, y / 16)
					var unit = Rect2i(x, y, 1, 1)
					if tiles.has(tile):
						tiles[tile][0] = tiles[tile][0].merge(unit)
						tiles[tile][1] += 1
					else:
						tiles[tile] = [unit, 1]
			peak = maxf(peak, d)
	var out = {
		"pixels_changed": different,
		"ratio": float(different) / (a.get_width() * a.get_height()),
		"peak": peak
	}
	if diff:
		if diff.save_png(job.image) != OK:
			return codec.fail("Cannot write diff")
		out.image = job.image
	if job.regions:
		var regions = []
		for tile in tiles.keys():
			if not tiles.has(tile):
				continue
			var pending = [tile]
			var area = tiles[tile][0]
			var count = 0
			while pending:
				var id = pending.pop_back()
				if not tiles.has(id):
					continue
				area = area.merge(tiles[id][0])
				count += tiles[id][1]
				tiles.erase(id)
				for step in [Vector2i.UP, Vector2i.DOWN, Vector2i.LEFT, Vector2i.RIGHT]:
					if tiles.has(id + step):
						pending.append(id + step)
			regions.append(
				{
					"rect": codec.encode(area),
					"pixels": count,
					"ratio": float(count) / area.get_area()
				}
			)
		regions.sort_custom(func(x, y): return x.pixels > y.pixels)
		out.merge(page(regions))
		out.changed_regions = out.items
		out.erase("items")
	return out
