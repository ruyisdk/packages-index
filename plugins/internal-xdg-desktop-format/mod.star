_EXEC_RESERVED_CHARS = [
    " ",
    "\t",
    "\n",
    "\r",
    "\"",
    "'",
    "\\",
    ">",
    "<",
    "~",
    "|",
    "&",
    ";",
    "$",
    "*",
    "?",
    "#",
    "(",
    ")",
    "`",
]


def _format_error(message, source_path):
    if source_path == None or source_path == "":
        return message
    return message + " (source " + source_path + ")"


def escape_value(value):
    """Escape a string for a Desktop Entry string value."""
    out = []
    for ch in value:
        if ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        else:
            out.append(ch)
    return "".join(out)


def unescape_value(value, source_path=None):
    """Decode Desktop Entry string escapes in a field value."""
    out = []
    skip_next = False
    length = len(value)
    for i in range(length):
        if skip_next:
            skip_next = False
            continue
        ch = value[i]
        if ch != "\\":
            out.append(ch)
            continue
        if i + 1 >= length:
            fail(
                _format_error(
                    "desktop entry value ends with a trailing backslash",
                    source_path,
                )
            )
        escaped = value[i + 1]
        if escaped == "s":
            out.append(" ")
        elif escaped == "n":
            out.append("\n")
        elif escaped == "t":
            out.append("\t")
        elif escaped == "r":
            out.append("\r")
        elif escaped == "\\":
            out.append("\\")
        else:
            fail(
                _format_error(
                    "invalid desktop entry escape sequence \\" + escaped,
                    source_path,
                )
            )
        skip_next = True
    return "".join(out)


def _needs_exec_quoting(argument):
    if argument == "":
        return True
    for ch in argument:
        if ch in _EXEC_RESERVED_CHARS:
            return True
    return False


def quote_exec_argument(argument):
    """Quote one Exec argument according to the Desktop Entry Exec rules."""
    if not _needs_exec_quoting(argument):
        return argument
    out = []
    for ch in argument:
        if ch == "\"" or ch == "`" or ch == "$" or ch == "\\":
            out.append("\\")
        out.append(ch)
    return "\"" + "".join(out) + "\""


def _parse_exec_arguments(exec_string, source_path=None):
    arguments = []
    current = []
    in_token = False
    in_quote = False
    skip_next = False
    length = len(exec_string)
    for i in range(length):
        if skip_next:
            skip_next = False
            continue
        ch = exec_string[i]
        if in_quote:
            if ch == "\"":
                in_quote = False
            elif ch == "\\":
                if i + 1 >= length:
                    fail(
                        _format_error(
                            "trailing backslash in quoted Exec argument",
                            source_path,
                        )
                    )
                current.append(exec_string[i + 1])
                skip_next = True
            else:
                current.append(ch)
            continue

        if ch == " " or ch == "\t" or ch == "\n" or ch == "\r":
            if in_token:
                arguments.append("".join(current))
                current = []
                in_token = False
        elif ch == "\"":
            in_quote = True
            in_token = True
        elif ch == "\\":
            if i + 1 >= length:
                fail(
                    _format_error(
                        "trailing backslash in Exec value",
                        source_path,
                    )
                )
            current.append(exec_string[i + 1])
            skip_next = True
            in_token = True
        else:
            current.append(ch)
            in_token = True

    if in_quote:
        fail(
            _format_error(
                "unterminated quoted argument in Exec value",
                source_path,
            )
        )
    if in_token:
        arguments.append("".join(current))
    return arguments


def decode_exec_value(value, source_path=None):
    """Decode a Desktop Entry Exec value into its argument strings."""
    return _parse_exec_arguments(
        unescape_value(value, source_path),
        source_path,
    )


def encode_exec_value(arguments):
    """Encode Exec argument strings as a Desktop Entry string value."""
    parts = []
    for argument in arguments:
        parts.append(quote_exec_argument(argument))
    return escape_value(" ".join(parts))


def rewrite_value_with_map(value, mapping, source_path=None):
    """Rewrite a string field value if its decoded form is in mapping.

    Returns (new_value, changed), leaving the original escaped value intact
    when no rewrite applies.
    """
    decoded = unescape_value(value, source_path)
    if decoded in mapping:
        replacement = mapping[decoded]
        if replacement != decoded:
            return escape_value(replacement), True
    return value, False


def rewrite_path_value(value, mapper, source_path=None):
    """Rewrite a string field value using mapper(decoded) -> str or None.

    Returns (new_value, changed), leaving the original escaped value intact
    when no rewrite applies.
    """
    if mapper == None:
        return value, False
    decoded = unescape_value(value, source_path)
    replacement = mapper(decoded)
    if replacement != None and replacement != decoded:
        return escape_value(replacement), True
    return value, False


def rewrite_exec_value(value, command_paths, source_path=None):
    """Rewrite the Exec program if it exactly names a mapped command.

    Field codes and remaining arguments are preserved. Returns
    (new_value, changed), leaving the original value intact on no match.
    """
    arguments = decode_exec_value(value, source_path)
    if len(arguments) == 0:
        return value, False
    program = arguments[0]
    if program in command_paths:
        replacement = command_paths[program]
        if replacement != program:
            new_arguments = list(arguments)
            new_arguments[0] = replacement
            return encode_exec_value(new_arguments), True
    return value, False


def _split_raw_lines(text):
    pieces = text.split("\n")
    count = len(pieces)
    result = []
    for i in range(count):
        piece = pieces[i]
        if i < count - 1:
            if len(piece) > 0 and piece[len(piece) - 1] == "\r":
                content = piece[0:len(piece) - 1]
                eol = "\r\n"
            else:
                content = piece
                eol = "\n"
            result.append({
                "content": content,
                "eol": eol,
                "raw": content + eol,
            })
        elif len(piece) > 0:
            result.append({
                "content": piece,
                "eol": "",
                "raw": piece,
            })
    return result


def parse_desktop_entry(text, source_path=None):
    """Parse and validate a UTF-8 Desktop Entry, preserving original lines."""
    lines = []
    groups = []
    groups_by_name = {}
    main_group = None
    actions = []
    current_group = None
    line_no = 0

    for raw_line in _split_raw_lines(text):
        line_no += 1
        content = raw_line["content"]
        eol = raw_line["eol"]
        raw = raw_line["raw"]
        stripped = content.strip()

        if stripped == "":
            lines.append({
                "kind": "blank",
                "raw": raw,
                "line_no": line_no,
            })
            continue

        if stripped.startswith("#"):
            lines.append({
                "kind": "comment",
                "raw": raw,
                "line_no": line_no,
            })
            continue

        if stripped.startswith("["):
            if not stripped.endswith("]") or len(stripped) < 3:
                fail(
                    _format_error(
                        "malformed group header at line " + str(line_no),
                        source_path,
                    )
                )
            name = stripped[1:len(stripped) - 1]
            if name == "" or "[" in name or "]" in name:
                fail(
                    _format_error(
                        "malformed group header at line " + str(line_no),
                        source_path,
                    )
                )
            if name in groups_by_name:
                fail(_format_error("duplicate group [" + name + "]", source_path))
            if name == "Desktop Entry":
                group_kind = "main"
                action_id = None
            elif name.startswith("Desktop Action "):
                action_id = name[len("Desktop Action "):].strip()
                if action_id == "":
                    fail(
                        _format_error(
                            "empty Desktop Action group name",
                            source_path,
                        )
                    )
                group_kind = "action"
            else:
                group_kind = "other"
                action_id = None
            group_line = {
                "kind": "group",
                "name": name,
                "group_kind": group_kind,
                "action_id": action_id,
                "raw": raw,
                "eol": eol,
                "line_no": line_no,
            }
            lines.append(group_line)
            group = {
                "name": name,
                "group_kind": group_kind,
                "action_id": action_id,
                "header": group_line,
                "entries": {},
            }
            groups.append(group)
            groups_by_name[name] = group
            current_group = group
            if group_kind == "main":
                main_group = group
            elif group_kind == "action":
                actions.append(group)
            continue

        equals = content.find("=")
        if equals < 0:
            fail(
                _format_error(
                    "malformed line at line " + str(line_no),
                    source_path,
                )
            )
        if current_group == None:
            fail(
                _format_error(
                    "key/value entry outside any group at line " + str(line_no),
                    source_path,
                )
            )
        key = content[0:equals].strip()
        if key == "":
            fail(
                _format_error(
                    "empty key at line " + str(line_no),
                    source_path,
                )
            )
        if key in current_group["entries"]:
            fail(
                _format_error(
                    "duplicate key " + key + " in group ["
                    + current_group["name"] + "]",
                    source_path,
                )
            )
        value = content[equals + 1:].strip()
        entry_line = {
            "kind": "entry",
            "group": current_group["name"],
            "group_kind": current_group["group_kind"],
            "action_id": current_group["action_id"],
            "key": key,
            "value": value,
            "original_value": value,
            "prefix": content[0:equals + 1],
            "eol": eol,
            "raw": raw,
            "line_no": line_no,
        }
        lines.append(entry_line)
        current_group["entries"][key] = entry_line

    parsed = {
        "lines": lines,
        "groups": groups,
        "main": main_group,
        "actions": actions,
    }
    validate_desktop_entry(parsed, source_path)
    return parsed


def validate_desktop_entry(parsed, source_path=None):
    """Validate required main-group keys of a parsed Desktop Entry."""
    main = parsed["main"]
    if main == None:
        fail(
            _format_error(
                "desktop entry is missing [Desktop Entry] group",
                source_path,
            )
        )
    entries = main["entries"]
    if "Type" not in entries:
        fail(
            _format_error(
                "desktop entry is missing required key Type",
                source_path,
            )
        )
    type_value = unescape_value(entries["Type"]["value"], source_path)
    if type_value != "Application":
        fail(_format_error("desktop entry Type must be Application", source_path))
    if "Name" not in entries:
        fail(
            _format_error(
                "desktop entry is missing required key Name",
                source_path,
            )
        )
    name_value = unescape_value(entries["Name"]["value"], source_path)
    if name_value.strip() == "":
        fail(_format_error("desktop entry Name must not be empty", source_path))
    if "Exec" not in entries:
        fail(
            _format_error(
                "desktop entry is missing required key Exec",
                source_path,
            )
        )
    exec_value = entries["Exec"]["value"]
    if exec_value.strip() == "":
        fail(_format_error("desktop entry Exec must not be empty", source_path))
    arguments = decode_exec_value(exec_value, source_path)
    if len(arguments) == 0:
        fail(_format_error("desktop entry Exec must not be empty", source_path))


def render_desktop_entry(parsed):
    """Render a parsed Desktop Entry, preserving untouched lines verbatim."""
    out = []
    for line in parsed["lines"]:
        if line["kind"] == "entry" and line["value"] != line["original_value"]:
            out.append(line["prefix"] + line["value"] + line["eol"])
        else:
            out.append(line["raw"])
    return "".join(out)


def rewrite_desktop_entry(
    parsed,
    command_paths=None,
    path_mapper=None,
    icon_mapper=None,
    source_path=None,
):
    """Rewrite path-bearing fields in main and Desktop Action groups.

    Exec and TryExec program names are mapped through command_paths; Path
    and Icon values are mapped through path_mapper and icon_mapper. Returns
    the number of rewritten entries.
    """
    if command_paths == None:
        command_paths = {}
    changed = 0
    for line in parsed["lines"]:
        if line["kind"] != "entry":
            continue
        group_kind = line["group_kind"]
        if group_kind != "main" and group_kind != "action":
            continue
        key = line["key"]
        new_value = line["value"]
        did_change = False
        if key == "Exec":
            new_value, did_change = rewrite_exec_value(
                line["value"], command_paths, source_path
            )
        elif key == "TryExec":
            new_value, did_change = rewrite_value_with_map(
                line["value"], command_paths, source_path
            )
        elif key == "Path":
            new_value, did_change = rewrite_path_value(
                line["value"], path_mapper, source_path
            )
        elif key == "Icon":
            new_value, did_change = rewrite_path_value(
                line["value"], icon_mapper, source_path
            )
        else:
            continue
        if did_change:
            line["value"] = new_value
            changed += 1
    return changed
