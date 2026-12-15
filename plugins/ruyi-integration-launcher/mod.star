RUYI = ruyi_plugin_rev(1)

load(
    "ruyi-plugin://internal-xdg-desktop-format",
    _parse_desktop_entry="parse_desktop_entry",
    _render_desktop_entry="render_desktop_entry",
    _rewrite_desktop_entry="rewrite_desktop_entry",
)

_DESKTOP_SUFFIX = ".desktop"
_DESKTOP_JINJA_SUFFIX = ".desktop.jinja"
_ICON_HICOLOR_PREFIX = "share/icons/hicolor/"
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _is_string(value):
    return (
        value != None
        and hasattr(value, "split")
        and hasattr(value, "startswith")
        and hasattr(value, "endswith")
    )


def _validate_path_param(params):
    if params == None or not hasattr(params, "get"):
        fail("launcher integration params must be a table")
    if "path" not in params:
        fail("launcher integration params missing required field 'path'")

    raw_path = params["path"]
    if _is_string(raw_path):
        if raw_path == "":
            fail("launcher integration field 'path' must not be empty")
        return raw_path

    if raw_path == None or not hasattr(raw_path, "append"):
        fail(
            "launcher integration field 'path' must be a string or a list of strings"
        )
    if len(raw_path) == 0:
        fail("launcher integration field 'path' list must not be empty")

    candidates = []
    for candidate in raw_path:
        if not _is_string(candidate):
            fail(
                "launcher integration field 'path' list entries must be strings"
            )
        if candidate == "":
            fail(
                "launcher integration field 'path' list entries must not be empty"
            )
        candidates.append(candidate)
    return candidates


def _validate_icons_param(params):
    if "icons" not in params:
        return []
    raw_icons = params["icons"]
    if (
        raw_icons == None
        or _is_string(raw_icons)
        or not hasattr(raw_icons, "append")
    ):
        fail(
            "launcher integration field 'icons' must be a list of strings "
            "or lists of strings"
        )
    if len(raw_icons) == 0:
        fail("launcher integration field 'icons' list must not be empty")

    representations = []
    for entry in raw_icons:
        if _is_string(entry):
            if entry == "":
                fail("launcher integration field 'icons' entries must not be empty")
            representations.append(entry)
            continue
        if entry == None or not hasattr(entry, "append"):
            fail(
                "launcher integration field 'icons' entries must be strings "
                "or lists of strings"
            )
        if len(entry) == 0:
            fail(
                "launcher integration field 'icons' candidate lists must not "
                "be empty"
            )
        candidates = []
        for candidate in entry:
            if not _is_string(candidate):
                fail(
                    "launcher integration field 'icons' list entries must be "
                    "strings"
                )
            if candidate == "":
                fail(
                    "launcher integration field 'icons' list entries must not "
                    "be empty"
                )
            candidates.append(candidate)
        representations.append(candidates)
    return representations


def _parse_hicolor_icon_path(relative_path):
    if not _is_string(relative_path) or not relative_path.startswith(
        _ICON_HICOLOR_PREFIX
    ):
        fail(
            "launcher icon source must use the hicolor layout "
            "share/icons/hicolor/<size>/<context>/<name>.<ext>: "
            + relative_path
        )
    remainder = relative_path[len(_ICON_HICOLOR_PREFIX):]
    parts = remainder.split("/")
    if len(parts) != 3:
        fail(
            "launcher icon source must use the hicolor layout "
            "share/icons/hicolor/<size>/<context>/<name>.<ext>: "
            + relative_path
        )
    size = parts[0]
    context = parts[1]
    filename = parts[2]
    for segment in parts:
        if segment == "" or segment == "." or segment == "..":
            fail(
                "launcher icon source has an invalid hicolor path segment: "
                + relative_path
            )
        if "\\" in segment or "\x00" in segment:
            fail(
                "launcher icon source has an invalid hicolor path: "
                + relative_path
            )

    if filename.endswith(".png"):
        extension = "png"
        name = filename[0:len(filename) - len(".png")]
    elif filename.endswith(".svg"):
        extension = "svg"
        name = filename[0:len(filename) - len(".svg")]
    else:
        fail(
            "launcher icon source must be a .png or .svg file: "
            + relative_path
        )
    if name == "" or name == "." or name == "..":
        fail("launcher icon source has an invalid icon name: " + relative_path)
    return {
        "name": name,
        "extension": extension,
        "size": size,
        "context": context,
    }


def _has_png_signature(content):
    if content == None or len(content) < len(_PNG_SIGNATURE):
        return False
    return content[0:len(_PNG_SIGNATURE)] == _PNG_SIGNATURE


def _skip_svg_whitespace(content, pos):
    length = len(content)
    for i in range(pos, length):
        byte = content[i]
        if byte == 32 or byte == 9 or byte == 13 or byte == 10:
            continue
        return i
    return length


def _skip_doctype(content, pos):
    length = len(content)
    quote = 0
    bracket_depth = 0
    for i in range(pos, length):
        byte = content[i]
        if quote != 0:
            if byte == quote:
                quote = 0
            continue
        if byte == 34 or byte == 39:
            quote = byte
        elif byte == 91:
            bracket_depth += 1
        elif byte == 93:
            if bracket_depth > 0:
                bracket_depth -= 1
        elif byte == 62 and bracket_depth == 0:
            return i + 1
    return -1


def _find_tag_end(content, pos):
    length = len(content)
    quote = 0
    for i in range(pos, length):
        byte = content[i]
        if quote != 0:
            if byte == quote:
                quote = 0
            continue
        if byte == 34 or byte == 39:
            quote = byte
        elif byte == 62:
            return i + 1
    return -1


def _has_svg_root(content):
    if content == None or len(content) == 0:
        return False
    length = len(content)
    pos = 0
    if length >= 3 and content[0:3] == b"\xef\xbb\xbf":
        pos = 3

    for _ in range(length + 1):
        pos = _skip_svg_whitespace(content, pos)
        if pos >= length:
            return False
        if content[pos:pos + 2] == b"<!":
            if content[pos:pos + 4] == b"<!--":
                end = content.find(b"-->", pos + 4)
                if end < 0:
                    return False
                pos = end + 3
                continue
            if content[pos:pos + 9] == b"<!DOCTYPE":
                pos = _skip_doctype(content, pos + 9)
                if pos < 0:
                    return False
                continue
            end = content.find(b">", pos + 2)
            if end < 0:
                return False
            pos = end + 1
            continue
        if content[pos:pos + 2] == b"<?":
            end = content.find(b"?>", pos + 2)
            if end < 0:
                return False
            pos = end + 2
            continue
        if content[pos:pos + 1] != b"<":
            return False

        name_start = pos + 1
        name_end = name_start
        found_separator = False
        for i in range(name_start, length):
            byte = content[i]
            if (
                byte == 32
                or byte == 9
                or byte == 13
                or byte == 10
                or byte == 47
                or byte == 62
            ):
                name_end = i
                found_separator = True
                break
        if not found_separator or name_end == name_start:
            return False
        name = content[name_start:name_end]
        if name != b"svg":
            pieces = name.split(b":")
            if len(pieces) != 2 or pieces[1] != b"svg":
                return False
        if _find_tag_end(content, name_end) < 0:
            return False
        return True
    return False


def _load_icon(ctx, representation):
    source = ctx.resolve_source(representation)
    relative_path = source.relative_path
    parsed = _parse_hicolor_icon_path(relative_path)
    content = source.read_bytes()
    if parsed["extension"] == "png":
        if not _has_png_signature(content):
            fail(
                "launcher icon source has an invalid PNG signature: "
                + relative_path
            )
    elif not _has_svg_root(content):
        fail(
            "launcher icon source is missing an SVG root element: "
            + relative_path
        )
    resource_id = ctx.resource_id(parsed["name"])
    destination = (
        "icons/hicolor/"
        + parsed["size"]
        + "/"
        + parsed["context"]
        + "/"
        + resource_id
        + "."
        + parsed["extension"]
    )
    return {
        "name": parsed["name"],
        "resource_id": resource_id,
        "destination": destination,
        "content": content,
        "relative_path": relative_path,
    }


def _icon_stem_from_local_path(value):
    if "/" not in value or value.startswith("/"):
        return None
    normalized = _normalize_relative_path(value)
    if normalized == None:
        return None
    basename = _basename(normalized)
    if basename.endswith(".png"):
        return basename[0:len(basename) - len(".png")]
    if basename.endswith(".svg"):
        return basename[0:len(basename) - len(".svg")]
    return None


def _basename(relative_path):
    parts = relative_path.split("/")
    return parts[len(parts) - 1]


def _logical_key_from_source(relative_path):
    basename = _basename(relative_path)
    logical_key = None
    if basename.endswith(_DESKTOP_JINJA_SUFFIX):
        logical_key = basename[0:len(basename) - len(_DESKTOP_JINJA_SUFFIX)]
    elif basename.endswith(_DESKTOP_SUFFIX):
        logical_key = basename[0:len(basename) - len(_DESKTOP_SUFFIX)]
    else:
        fail(
            "launcher desktop entry source must end with .desktop or "
            ".desktop.jinja: " + relative_path
        )

    if logical_key == "" or logical_key == "." or logical_key == "..":
        fail(
            "launcher desktop entry source has an invalid basename: "
            + relative_path
        )
    for ch in logical_key:
        if ch == "/" or ch == "\\" or ch == "\x00":
            fail(
                "launcher desktop entry source has an invalid basename: "
                + relative_path
            )
    return logical_key


def _normalize_relative_path(value):
    parts = value.split("/")
    normalized = []
    for part in parts:
        if part == "" or part == ".":
            continue
        if part == "..":
            if len(normalized) == 0:
                return None
            normalized = normalized[0:len(normalized) - 1]
        else:
            normalized.append(part)
    if len(normalized) == 0:
        return None
    return "/".join(normalized)


def _join_package_root(root, relative_path):
    if root.endswith("/"):
        return root + relative_path
    return root + "/" + relative_path


def _map_package_relative_path(value, root):
    if value == "" or value.startswith("/"):
        return None
    normalized = _normalize_relative_path(value)
    if normalized == None:
        return None
    return _join_package_root(root, normalized)


def _map_package_icon_reference(value, root):
    if "/" not in value:
        return None
    return _map_package_relative_path(value, root)


def generate_integration_v1(ctx):
    path_param = _validate_path_param(ctx.params)
    icon_representations = _validate_icons_param(ctx.params)
    source = ctx.resolve_source(path_param)
    source_path = source.relative_path
    logical_key = _logical_key_from_source(source_path)

    icons = []
    seen_destinations = {}
    for representation in icon_representations:
        icon = _load_icon(ctx, representation)
        destination = icon["destination"]
        if destination in seen_destinations:
            fail("launcher icon outputs duplicate destination: " + destination)
        seen_destinations[destination] = True
        icons.append(icon)

    text = source.read_text()
    if source_path.endswith(".jinja"):
        text = RUYI.jinja2.render(text)

    parsed = _parse_desktop_entry(text, source_path)
    root = ctx.package.root
    icon_names = {}
    for icon in icons:
        icon_names[icon["name"]] = icon["resource_id"]

    def map_path(value):
        return _map_package_relative_path(value, root)

    def map_icon(value):
        if value in icon_names:
            return icon_names[value]
        stem = _icon_stem_from_local_path(value)
        if stem != None and stem in icon_names:
            return icon_names[stem]
        return _map_package_icon_reference(value, root)

    _rewrite_desktop_entry(
        parsed,
        ctx.commands,
        map_path,
        map_icon,
        source_path,
    )
    rendered = _render_desktop_entry(parsed)
    resource_id = ctx.resource_id(logical_key)
    outputs = [
        ctx.file(
            "data_home",
            "applications/" + resource_id + ".desktop",
            rendered,
        )
    ]
    for icon in icons:
        outputs.append(
            ctx.file(
                "data_home",
                icon["destination"],
                icon["content"],
            )
        )
    return outputs
