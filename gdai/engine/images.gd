extends RefCounted
var img
var threshold
var codec


func analyze(job, helper):
	codec = helper
	if job.action == "imports":
		var results = []
		for file in job.files:
			results.append(import_status(file))
		return {"rows": results}
	img = Image.load_from_file(job.path)
	if not img:
		return codec.fail("Unreadable image")
	threshold = job.alpha
	var full = Rect2i(Vector2i.ZERO, img.get_size())
	var rects = []
	if job.has("regions"):
		for cell in job.regions:
			var a = cell.rect
			var r = Rect2i(a[0], a[1], a[2], a[3])
			if not full.encloses(r):
				return codec.fail("Out of range region")
			rects.append(r)
	elif job.has("grid"):
		var cols = int(job.grid[0])
		var rows = int(job.grid[1])
		if full.size.x % cols or full.size.y % rows:
			return codec.fail("Uneven grid")
		var s = Vector2i(full.size.x / cols, full.size.y / rows)
		for i in cols * rows:
			rects.append(Rect2i(Vector2i(i % cols, i / cols) * s, s))
	else:
		for row in bands(full, false):
			for col in bands(row, true):
				rects.append(col)
				if rects.size() > 4096:
					return codec.fail("Too many regions, raise alpha")
	var items = []
	for rect in rects:
		items.append(measure(rect))
	if job.preview:
		img.convert(Image.FORMAT_RGBA8)
		for item in items:
			var a = item.rect
			if job.bounds:
				img.fill_rect(Rect2i(a[0], a[1], a[2], 1), Color.CYAN)
				img.fill_rect(Rect2i(a[0], a[1] + a[3] - 1, a[2], 1), Color.CYAN)
				img.fill_rect(Rect2i(a[0], a[1], 1, a[3]), Color.CYAN)
				img.fill_rect(Rect2i(a[0] + a[2] - 1, a[1], 1, a[3]), Color.CYAN)
			if job.anchors:
				var pt = item.anchor
				img.fill_rect(Rect2i(pt[0] - 5, pt[1] - 1, 11, 3).intersection(full), Color.ORANGE)
				img.fill_rect(Rect2i(pt[0] - 1, pt[1] - 5, 3, 11).intersection(full), Color.ORANGE)
		if img.save_png(job.preview) != OK:
			return codec.fail("Cannot save preview")
	return {"size": codec.encode(full.size), "regions": items}


# Split only along fully transparent gutters. Touching objects need explicit rectangles.
func bands(rect, horizontal):
	var start = -1
	var all = []
	var n = rect.size.x if horizontal else rect.size.y
	for i in n + 1:
		var found = false
		if i < n:
			for j in rect.size.y if horizontal else rect.size.x:
				if (
					(
						img
						. get_pixelv(
							rect.position + (Vector2i(i, j) if horizontal else Vector2i(j, i))
						)
						. a
					)
					> threshold
				):
					found = true
					break
		if found and start < 0:
			start = i
		if not found and start >= 0:
			if horizontal:
				all.append(Rect2i(rect.position.x + start, rect.position.y, i - start, rect.size.y))
			else:
				all.append(Rect2i(rect.position.x, rect.position.y + start, rect.size.x, i - start))
			start = -1
	return all


func measure(rect):
	var low = rect.end
	var high = rect.position
	var n = 0
	for y in range(rect.position.y, rect.end.y):
		for x in range(rect.position.x, rect.end.x):
			if img.get_pixel(x, y).a <= threshold:
				continue
			n += 1
			var pt = Vector2i(x, y)
			low = low.min(pt)
			high = high.max(pt + Vector2i.ONE)
	if n == 0:
		return {
			"rect": codec.encode(rect), "anchor": codec.encode(rect.get_center()), "empty": true
		}
	return {
		"rect": codec.encode(rect),
		"bounds": codec.encode(Rect2i(low, high - low)),
		"anchor": [(low.x + high.x) / 2, high.y],
		"baseline": high.y,
		"margin":
		[low.x - rect.position.x, low.y - rect.position.y, rect.end.x - high.x, rect.end.y - high.y]
	}


func import_status(file):
	var cfg = ConfigFile.new()
	var row = {"file": file, "issues": []}
	if cfg.load(file + ".import") != OK:
		row.issues.append("missing_sidecar")
		return row
	row.importer = cfg.get_value("remap", "importer", "")
	if row.importer in ["keep", "skip"]:
		return row
	var imported = cfg.get_value("remap", "path", "")
	if imported and not FileAccess.file_exists(imported):
		row.issues.append("missing_cache")
		return row
	if not ResourceLoader.exists(file):
		row.issues.append("unavailable")
		return row
	var asset = load(file)
	if not asset:
		row.issues.append("load_failed")
		return row
	row.type = asset.get_class()
	if asset is Texture2D:
		var image = asset.get_image()
		if not image:
			row.issues.append("no_image")
			return row
		row.size = codec.encode(image.get_size())
		row.mipmaps = image.get_mipmap_count()
		row.format = image.get_format()
		row.config = {
			"mipmaps": cfg.get_value("params", "mipmaps/generate", false),
			"compression": cfg.get_value("params", "compress/mode", null)
		}
		if (
			file.get_extension().to_lower()
			in ["png", "webp", "jpg", "jpeg", "bmp", "tga", "hdr", "exr"]
		):
			var source = Image.load_from_file(ProjectSettings.globalize_path(file))
			if source:
				row.source = {
					"size": codec.encode(source.get_size()),
					"alpha": source.detect_alpha(),
					"format": source.get_format()
				}
				if (
					source.get_size() != image.get_size()
					and not cfg.get_value("params", "process/size_limit", 0)
				):
					row.issues.append("size")
		if image.get_size() != Vector2i.ONE and row.config.mipmaps != image.has_mipmaps():
			row.issues.append("mipmaps")
	elif asset is AudioStream:
		row.seconds = asset.get_length()
	elif asset is Font:
		row.family = asset.get_font_name()
	return row
