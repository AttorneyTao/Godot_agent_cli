extends SceneTree


# Generic static scene query. The argument is passed through the CLI after --.
func _initialize():
	var args = OS.get_cmdline_user_args()
	if args.is_empty():
		printerr("Missing resource path")
		quit(1)
		return
	var scene = load(args[0])
	if not scene is PackedScene:
		quit(1)
		return
	var state = scene.get_state()
	var counts = {}
	for index in state.get_node_count():
		var kind = str(state.get_node_type(index))
		if not kind:
			kind = "instance"
		counts[kind] = counts.get(kind, 0) + 1
	print("GDAI_RESULT ", JSON.stringify(counts))
	quit()
