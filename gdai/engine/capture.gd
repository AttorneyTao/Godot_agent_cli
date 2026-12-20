extends SceneTree
var job: Dictionary
var codec
var inputs
var viewport
var surface
var ticks = 0
var problem = ""
var result = {}
var rows = []
var shots = []
var previous
var movie
var started
var missing = false


func _initialize():
	job = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("GDAI_CAPTURE_JOB")))
	var dir = get_script().resource_path.get_base_dir()
	codec = load(dir + "/values.gd").new()
	inputs = load(dir + "/events.gd").new()
	start.call_deferred()


func finish():
	if problem != "":
		result.error = problem
	if codec.problem != "":
		result.error = codec.problem
	var f = FileAccess.open(job.done, FileAccess.WRITE)
	f.store_string(JSON.stringify(result))
	f.close()
	if movie:
		movie.close()
	# In fixed-FPS captures the audio thread can outlive a short scene.
	# Release active players and let the mixer consume the stop commands.
	var playing = false
	if active():
		for kind in ["AudioStreamPlayer", "AudioStreamPlayer2D", "AudioStreamPlayer3D"]:
			for player in active().find_children("*", kind, true, false):
				if player.playing:
					player.stop()
					playing = true
	if playing:
		paused = true
		for i in 8:
			OS.delay_msec(12)
			await process_frame
	quit()


func start():
	var path = (
		job.scene if job.scene else ProjectSettings.get_setting("application/run/main_scene", "")
	)
	if not path:
		problem = "Missing main scene"
		finish()
		return
	viewport = root
	if not job.render:
		var size = job.get(
			"size",
			[
				ProjectSettings.get_setting("display/window/size/viewport_width"),
				ProjectSettings.get_setting("display/window/size/viewport_height")
			]
		)
		root.size = Vector2i(size[0], size[1])
	if job.get("offscreen", false):
		root.mode = Window.MODE_MINIMIZED
		viewport = SubViewport.new()
		viewport.size = Vector2i(job.size[0], job.size[1])
		if root.content_scale_size.x > 0:
			viewport.size_2d_override = root.content_scale_size
			viewport.size_2d_override_stretch = true
		viewport.render_target_update_mode = SubViewport.UPDATE_ALWAYS
		root.add_child(viewport)
		var scene = load(path)
		if not scene is PackedScene:
			problem = "Expected PackedScene"
			await finish()
			return
		surface = scene.instantiate()
		viewport.add_child(surface)
		movie = FileAccess.open(job.stream + ".0", FileAccess.WRITE)
	else:
		if change_scene_to_file(path) != OK:
			problem = "Cannot start scene"
			finish()
			return
		await scene_changed
	await process_frame
	if job.has("steps"):
		await scenario()
	else:
		await play()
	await finish()


func active():
	return surface if surface else current_scene


func inject(e):
	inputs.inject(viewport, active(), e, job.get("offscreen", false))
	if inputs.problem:
		problem = inputs.problem


func advance():
	if job.render and not movie:
		await RenderingServer.frame_post_draw
	await process_frame
	ticks += 1
	if movie:
		RenderingServer.force_draw(false, 1.0 / job.fps)
		if ticks > 1 and (ticks - 1) % int(job.segment) == 0:
			movie.close()
			movie = FileAccess.open(
				job.stream + "." + str(int((ticks - 1) / job.segment)), FileAccess.WRITE
			)
		movie.store_buffer(viewport.get_texture().get_image().save_jpg_to_buffer(0.96))


func value(path, key, optional = false):
	missing = false
	var obj = active()
	if obj and not path.begins_with("/") and not ".." in path.split("/"):
		obj = obj.get_node_or_null(path)
	else:
		obj = null
	for part in key.replace("[", ".").replace("]", "").split("."):
		if obj is Dictionary and obj.has(part):
			obj = obj[part]
		elif obj is Array and part.is_valid_int() and int(part) >= 0 and int(part) < obj.size():
			obj = obj[int(part)]
		elif obj is Object and part in obj:
			obj = obj.get(part)
		elif obj is Vector2 and part in ["x", "y"]:
			obj = obj[part]
		elif obj is Vector3 and part in ["x", "y", "z"]:
			obj = obj[part]
		else:
			missing = true
			if not optional:
				problem = "Unknown live property: " + path + " / " + key
			return null
	return codec.encode(obj)


func sample(path, props):
	var row = [ticks]
	for key in props:
		row.append(value(path, key))
	return row


func equal(a, b, tol):
	if (a is int or a is float) and (b is int or b is float):
		return abs(a - b) <= tol
	if a is Array and b is Array:
		if a.size() != b.size():
			return false
		for i in a.size():
			if not equal(a[i], b[i], tol):
				return false
		return true
	return typeof(a) == typeof(b) and a == b


func test(v, x):
	if v.has("equals"):
		return equal(x, v.equals, 0)
	if v.has("not_equals"):
		return not equal(x, v.not_equals, 0)
	if v.has("near"):
		return equal(x, v.near, v.get("tolerance", 0.001))
	if not (x is int or x is float):
		return false
	for op in ["gt", "gte", "lt", "lte"]:
		if not v.has(op):
			continue
		var y = v[op]
		if not (y is int or y is float):
			return false
		match op:
			"gt":
				return x > y
			"gte":
				return x >= y
			"lt":
				return x < y
			"lte":
				return x <= y
	return false


func scenario():
	result = {"steps": 0, "assertions": 0, "failures": 0}
	for step in job.steps:
		result.steps += 1
		var key = step.keys()[0]
		var v = step[key]
		var path = v.get("node", ".") if v is Dictionary else "."
		var detail = {}
		match key:
			"input":
				inject(v)
			"wait_frames":
				for i in int(v):
					await advance()
			"read":
				var item = {"frame": ticks, "node": path}
				for prop in v.props:
					item[prop] = value(path, prop)
				rows.append(item)
			"sample":
				for i in int(v.frames):
					await advance()
					if (i + 1) % int(v.get("every", 1)) == 0:
						rows.append(sample(path, v.props))
			"screenshot":
				if ticks == 0:
					await advance()
				if viewport.get_texture().get_image().save_png(v) != OK:
					problem = "Screenshot failed"
				else:
					shots.append(v)
			_:
				result.assertions += 1
				var got = value(path, v.property, key == "wait_until")
				if key == "wait_until":
					for i in int(v.get("timeout", 120)):
						if not missing and test(v, got):
							break
						await advance()
						got = value(path, v.property, true)
					if missing:
						problem = "Missing property after timeout: " + v.property
				elif key == "assert_delta":
					for i in int(v.get("frames", 1)):
						await advance()
					var after = value(path, v.property)
					if (got is int or got is float) and (after is int or after is float):
						got = after - got
					elif got is Array and after is Array and got.size() == after.size():
						for i in got.size():
							if not (
								typeof(after[i]) in [TYPE_FLOAT, TYPE_INT]
								and typeof(got[i]) in [TYPE_FLOAT, TYPE_INT]
							):
								problem = "Delta expects numbers or vectors"
								break
							got[i] = after[i] - got[i]
					else:
						problem = "Delta expects numbers or vectors"
				if not test(v, got):
					detail = {"expected": v, "actual": got}
		if problem or not detail.is_empty():
			if problem:
				detail.reason = problem
			detail.step = result.steps
			detail.frame = ticks
			result.failures += 1
			if not result.has("errors"):
				result.errors = []
			if result.errors.size() < 8:
				if job.has("failure_dir"):
					if ticks == 0:
						await advance()
					var file = job.failure_dir.path_join(
						"failure-%d-%d.png" % [Time.get_ticks_usec(), result.steps]
					)
					if viewport.get_texture().get_image().save_png(file) == OK:
						detail.image = file
				result.errors.append(detail)
			if job.stop or problem:
				break
	if result.failures:
		problem = "Scenario failed"
	result.frames = ticks
	if shots:
		result.artifacts = shots
	if rows:
		paginate()


func paginate():
	var end = int(job.offset + job.limit)
	result.items = rows.slice(int(job.offset), end)
	result.total = rows.size()
	if end < rows.size():
		result.next = end


func play():
	var monitor = job.get("profile", false)
	if monitor:
		for i in int(job.warmup):
			await advance()
		ticks = 0
		started = Time.get_ticks_usec()
	var requested = {}
	for t in job.get("samples", []):
		requested[int(t)] = true
	var selection = {}
	for i in job.get("selection", []):
		selection[int(i)] = true
	for i in int(job.frames):
		for e in job.events.get(str(i), []):
			inject(e)
			if problem:
				return
		await advance()
		if monitor:
			var now = Time.get_ticks_usec()
			rows.append(
				[
					ticks,
					(now - started) / 1000.0,
					Performance.get_monitor(Performance.TIME_PHYSICS_PROCESS) * 1000.0,
					Performance.get_monitor(Performance.MEMORY_STATIC),
					Performance.get_monitor(Performance.OBJECT_NODE_COUNT),
					Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME)
				]
			)
			started = now
		elif requested.has(ticks) or (job.has("every") and ticks % int(job.every) == 0):
			rows.append(sample(job.at, job.props))
			if problem:
				return
		if selection.has(i) or job.has("threshold"):
			select_image(i)
	if job.has("samples"):
		result.fields = ["frame"] + job.props
		paginate()
	elif monitor or job.has("every"):
		result.rows = rows
	elif job.get("live", false):
		result = codec.inspect_tree(current_scene, job)
	if job.has("image"):
		save_image()
	if job.has("sheet"):
		sheet()


func save_image():
	var img = viewport.get_texture().get_image()
	var rect = Rect2i(Vector2i.ZERO, img.get_size())
	if job.has("rect"):
		rect = Rect2i(job.rect[0], job.rect[1], job.rect[2], job.rect[3])
	if job.has("node"):
		var node = codec.lookup(active(), job.node)
		if not node is CanvasItem:
			problem = "Need Control or a 2D item with get_rect, or use --rect"
			return
		var bounds
		if node is Control:
			bounds = Rect2(Vector2.ZERO, node.size)
		elif node.has_method("get_rect"):
			bounds = node.get_rect()
		else:
			problem = "Node has no bounds, use --rect"
			return
		rect = Rect2i(
			viewport.get_stretch_transform() * node.get_global_transform_with_canvas() * bounds
		)
	rect = rect.grow(int(job.get("padding", 0))).intersection(Rect2i(Vector2i.ZERO, img.get_size()))
	if not rect.has_area():
		problem = "Empty screenshot region"
		return
	img = img.get_region(rect)
	var scale = job.get("scale", 1.0)
	if scale != 1.0:
		if rect.get_area() * scale * scale > 33554432:
			problem = "Screenshot too large"
			return
		img.resize(
			maxi(1, int(rect.size.x * scale)),
			maxi(1, int(rect.size.y * scale)),
			Image.INTERPOLATE_LANCZOS
		)
	if img.save_png(job.image) != OK:
		problem = "Cannot write PNG"
	result.size = [img.get_width(), img.get_height()]


func select_image(i):
	var img = viewport.get_texture().get_image()
	img.convert(Image.FORMAT_RGBA8)
	if job.has("threshold"):
		var thumb = img.duplicate()
		thumb.resize(48, 27, Image.INTERPOLATE_BILINEAR)
		if previous:
			var delta = 0.0
			for x in 48:
				for y in 27:
					var d = thumb.get_pixel(x, y) - previous.get_pixel(x, y)
					delta += abs(d.r) + abs(d.g) + abs(d.b)
			if delta / (48 * 27 * 3) < job.threshold:
				return
		previous = thumb
		if shots.size() >= job.cap:
			return
	var w = int(job.width / job.columns)
	img.resize(
		w, maxi(1, roundi(float(img.get_height()) * w / img.get_width())), Image.INTERPOLATE_LANCZOS
	)
	shots.append(img)
	if not result.has("selected"):
		result.selected = []
	result.selected.append(i)


func sheet():
	if shots.is_empty():
		problem = "No frames captured"
		return
	var size = shots[0].get_size()
	var columns = int(job.columns)
	var height = ceili(float(shots.size()) / columns) * size.y
	if height * job.width > 33554432:
		problem = "Sheet too large"
		return
	var canvas = Image.create(int(job.width), height, false, Image.FORMAT_RGBA8)
	for i in shots.size():
		canvas.blit_rect(
			shots[i], Rect2i(Vector2i.ZERO, size), Vector2i(i % columns, i / columns) * size
		)
	if canvas.save_png(job.sheet) != OK:
		problem = "Cannot write sheet"
