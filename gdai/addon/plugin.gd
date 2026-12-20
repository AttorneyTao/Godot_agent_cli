@tool
extends EditorPlugin

const Values = preload("values.gd")
const INBOX = "res://.godot/gdai"
var session := ""
var elapsed := 0.0


func _enter_tree():
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(INBOX))
	session = str(OS.get_process_id()) + "-" + str(Time.get_ticks_usec())
	var f = FileAccess.open(INBOX + "/session", FileAccess.WRITE)
	if f:
		f.store_string(session)
	set_process(true)


func _exit_tree():
	set_process(false)
	if (
		FileAccess.file_exists(INBOX + "/session")
		and FileAccess.get_file_as_string(INBOX + "/session") == session
	):
		DirAccess.remove_absolute(ProjectSettings.globalize_path(INBOX + "/session"))


func _process(dt):
	elapsed += dt
	if elapsed < .1:
		return
	elapsed = 0.0
	for name in DirAccess.get_files_at(INBOX):
		if not name.ends_with(".req"):
			continue
		var path = INBOX + "/" + name
		var request = JSON.parse_string(FileAccess.get_file_as_string(path))
		if not request is Dictionary or request.get("session") != session:
			continue
		if DirAccess.remove_absolute(ProjectSettings.globalize_path(path)) != OK:
			continue
		if request.get("expires", 0) <= Time.get_unix_time_from_system():
			continue
		var result = handle(request)
		var f = FileAccess.open(path + ".partial", FileAccess.WRITE)
		if not f:
			continue
		f.store_string(JSON.stringify(result))
		f.close()
		DirAccess.rename_absolute(
			ProjectSettings.globalize_path(path + ".partial"),
			ProjectSettings.globalize_path(path + ".answer")
		)


func handle(job):
	var scene = EditorInterface.get_edited_scene_root()
	var action = job.get("action")
	var selection = EditorInterface.get_selection()
	if action == "status":
		return {
			"scene": scene.scene_file_path if scene else null,
			"playing": EditorInterface.is_playing_scene(),
			"pid": OS.get_process_id()
		}
	if action == "stop":
		EditorInterface.stop_playing_scene()
		return {"requested": "stop"}
	if action == "open":
		var path = job.get("file", "")
		if (
			not path.begins_with("res://")
			or ".." in path.split("/")
			or not ResourceLoader.exists(path)
		):
			return {"error": "Invalid scene path"}
		EditorInterface.open_scene_from_path(path)
		return {"requested": path}
	if not scene:
		return {"error": "Open a scene first"}
	if action == "play":
		EditorInterface.play_current_scene()
		return {"requested": "play"}
	if action == "save":
		if DisplayServer.get_name() == "headless":
			# The dummy renderer cannot generate editor thumbnails.
			if not scene.scene_file_path:
				return {"error": "Save a new scene in the editor first"}
			EditorInterface.save_scene_as(scene.scene_file_path, false)
			if scene.scene_file_path in EditorInterface.get_unsaved_scenes():
				return {"error": "Editor could not save the scene"}
		else:
			var code = EditorInterface.save_scene()
			if code != OK:
				return {"error": error_string(code)}
		return {"saved": scene.scene_file_path}
	if action in ["tree", "selected"]:
		var nodes = selection.get_selected_nodes() if action == "selected" else [scene]
		if action == "tree":
			nodes.append_array(scene.find_children("*", "", true, false))
		var rows = []
		var end = int(job.offset + job.limit)
		for node in nodes.slice(int(job.offset), end):
			rows.append([str(scene.get_path_to(node)), node.get_class()])
		var result = {"items": rows, "total": nodes.size()}
		if nodes.size() > end:
			result.next = end
		return result
	var address = str(job.get("path", ""))
	if address == "" or address.begins_with("/") or ".." in address.split("/") or ":" in address:
		return {"error": "Invalid node path"}
	var node = scene.get_node_or_null(NodePath(address))
	if not node or (node != scene and not scene.is_ancestor_of(node)):
		return {"error": "Node not found"}
	if action == "select":
		selection.clear()
		selection.add_node(node)
		EditorInterface.edit_node(node)
		return {"selected": address}
	if action == "set":
		if node != scene and node.owner != scene:
			return {"error": "Instance internals are read-only"}
		var codec = Values.new()
		var updates = {}
		for key in job.props:
			var prop = codec.property(node, key)
			if not prop or key == "script" or prop.type == TYPE_OBJECT:
				return {"error": "Unsupported live property: " + key}
			updates[key] = codec.decode(job.props[key], prop)
			if codec.problem:
				return {"error": codec.problem}
		var undo = get_undo_redo()
		undo.create_action("gdai " + address, UndoRedo.MERGE_DISABLE, scene)
		for key in updates:
			undo.add_do_property(node, key, updates[key])
			undo.add_undo_property(node, key, node.get(key))
		undo.commit_action()
		return {"updated": updates.keys(), "node": address, "undoable": true}
	return {"error": "Unknown editor action"}
