extends RefCounted
# Coordinates are in the viewport's logical canvas. Pass key events through
# Input too, so polling games and event-driven Controls see the same keys.
var problem = ""
var mouse = Vector2.ZERO


func vec(v):
	return Vector2(v[0], v[1])


func send(vp, e, local):
	if local:
		vp.push_input(e, true)
	else:
		Input.parse_input_event(e)
		Input.flush_buffered_events()


func inject(vp, scene, e, offscreen):
	if e.has("motion"):
		var ev = InputEventMouseMotion.new()
		ev.position = vec(e.motion)
		ev.global_position = ev.position
		ev.relative = vec(e.relative) if e.has("relative") else ev.position - mouse
		mouse = ev.position
		if e.has("held"):
			ev.button_mask = 1 << ["left", "right", "middle"].find(e.held)
		send(vp, ev, true)
		return
	if e.has("joy_axis"):
		var axis = InputEventJoypadMotion.new()
		axis.device = int(e.get("device", 0))
		axis.axis = int(e.joy_axis)
		axis.axis_value = e.value
		send(vp, axis, offscreen)
		return
	for i in int(abs(e.get("wheel", 1))):
		for down in [e.pressed] if e.has("pressed") else [true, false]:
			var ev
			var local = offscreen
			if e.has("action"):
				if not InputMap.has_action(e.action):
					problem = "Unknown input action: " + e.action
					return
				ev = InputEventAction.new()
				ev.action = e.action
			elif e.has("key"):
				var parts = e.key.to_lower().split("+")
				ev = InputEventKey.new()
				ev.keycode = OS.find_keycode_from_string(parts[-1])
				if ev.keycode == KEY_NONE:
					problem = "Unknown key: " + e.key
					return
				for mod in parts.slice(0, parts.size() - 1):
					match mod:
						"shift":
							ev.shift_pressed = true
						"ctrl", "control":
							ev.ctrl_pressed = true
						"meta", "cmd", "command":
							ev.meta_pressed = true
						"alt", "option":
							ev.alt_pressed = true
						_:
							problem = "Unknown modifier: " + mod
							return
			elif e.has("joy_button"):
				ev = InputEventJoypadButton.new()
				ev.button_index = int(e.joy_button)
				ev.device = int(e.get("device", 0))
			else:
				local = true
				ev = InputEventMouseButton.new()
				ev.button_index = ["", "left", "right", "middle"].find(e.get("button", "left"))
				if e.has("wheel"):
					ev.button_index = (
						MOUSE_BUTTON_WHEEL_UP if e.wheel > 0 else MOUSE_BUTTON_WHEEL_DOWN
					)
					if e.has("position"):
						mouse = vec(e.position)
				elif e.has("click_node"):
					var path = e.click_node
					var control = (
						scene.get_node_or_null(path)
						if not path.begins_with("/") and not ".." in path.split("/")
						else null
					)
					if not control is Control or not control.is_visible_in_tree():
						problem = "Expected visible Control: " + path
						return
					mouse = control.get_global_transform_with_canvas() * (control.size * 0.5)
				else:
					mouse = vec(e.click)
				ev.position = mouse
				ev.global_position = mouse
				ev.double_click = e.get("double", false)
				if down:
					ev.button_mask = 1 << (ev.button_index - 1)
			ev.pressed = down
			send(vp, ev, local)
