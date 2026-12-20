extends SceneTree


func _initialize():
	var args = OS.get_cmdline_user_args()
	if args.is_empty():
		quit(1)
		return
	var scene = load(args[0])
	if not scene is PackedScene:
		quit(1)
		return
	var node = scene.instantiate()
	if node == null:
		quit(1)
		return
	print("PASS loaded ", args[0])
	node.free()
	quit()
