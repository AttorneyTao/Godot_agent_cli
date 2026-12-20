extends SceneTree
# The driver changes to the real scene so current_scene and autoloads behave normally.
var request: Dictionary


func _initialize():
	var file = OS.get_environment("GDAI_CAPTURE_JOB")
	request = JSON.parse_string(FileAccess.get_file_as_string(file))
	start.call_deferred()


func start():
	var path = request.scene
	if not path:
		path = ProjectSettings.get_setting("application/run/main_scene", "")
	if not path or change_scene_to_file(path) != OK:
		push_error("Cannot start the requested scene")
		quit(1)
		return
	await scene_changed
	for i in int(request.frames):
		# One injected event batch per rendered frame, independent of physics ticks.
		await process_frame
		for event in request.events.get(str(i), []):
			if not InputMap.has_action(event.action):
				push_error("Unknown input action: " + event.action)
				quit(1)
				return
			var key = InputEventAction.new()
			key.action = event.action
			key.pressed = event.pressed
			Input.parse_input_event(key)
			Input.flush_buffered_events()
		if request.render:
			await RenderingServer.frame_post_draw
	var answer = {}
	if request.get("live", false):
		if not request.render:
			await process_frame
		var codec = load(get_script().resource_path.get_base_dir() + "/values.gd").new()
		answer = codec.inspect_tree(current_scene, request)
		if codec.problem:
			answer = {"error": codec.problem}
	if request.image:
		var code = root.get_texture().get_image().save_png(request.image)
		if code != OK:
			push_error(error_string(code))
			quit(1)
			return
	var f = FileAccess.open(request.done, FileAccess.WRITE)
	f.store_string(JSON.stringify(answer))
	f.close()
	quit()
