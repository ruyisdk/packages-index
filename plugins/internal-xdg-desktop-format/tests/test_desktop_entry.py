import builtins
import pathlib
import unittest

_HELPER_PATH = pathlib.Path(__file__).resolve().parent.parent / "mod.star"
_HELPER_FUNCS = None


class DesktopEntryError(ValueError):
    pass


def _fail(*args):
    raise DesktopEntryError("".join(str(arg) for arg in args))


def _helper():
    global _HELPER_FUNCS
    if _HELPER_FUNCS is None:
        source = _HELPER_PATH.read_text(encoding="utf-8")
        namespace = {
            "__builtins__": builtins,
            "fail": _fail,
        }
        exec(compile(source, str(_HELPER_PATH), "exec"), namespace)
        _HELPER_FUNCS = namespace
    return _HELPER_FUNCS


class DesktopEntryParsingTests(unittest.TestCase):
    def test_parses_main_action_and_other_groups(self):
        h = _helper()
        text = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Demo\n"
            "Name[zh_CN]=演示\n"
            "Exec=demo %F\n"
            "\n"
            "[Desktop Action window]\n"
            "Name[zh_CN]=新窗口\n"
            "Exec=demo --new-window %U\n"
            "\n"
            "[X-Other]\n"
            "Custom=value\n"
        )

        parsed = h["parse_desktop_entry"](text)

        self.assertEqual(parsed["main"]["name"], "Desktop Entry")
        self.assertEqual(parsed["main"]["group_kind"], "main")
        self.assertEqual(parsed["main"]["entries"]["Type"]["value"], "Application")
        self.assertEqual(parsed["main"]["entries"]["Name[zh_CN]"]["value"], "演示")
        self.assertEqual(len(parsed["actions"]), 1)
        action = parsed["actions"][0]
        self.assertEqual(action["group_kind"], "action")
        self.assertEqual(action["action_id"], "window")
        self.assertEqual(action["entries"]["Exec"]["value"], "demo --new-window %U")
        self.assertEqual(len(parsed["groups"]), 3)
        self.assertEqual(parsed["groups"][2]["group_kind"], "other")
        self.assertEqual(parsed["groups"][2]["entries"]["Custom"]["value"], "value")

    def test_round_trips_all_untouched_lines_byte_for_byte(self):
        h = _helper()
        text = (
            "# leading comment\n"
            "\n"
            "   \n"
            "[Desktop Entry]\n"
            "Type = Application\n"
            "Name=Demo\n"
            "X-Unknown=v a l u e\n"
            "Exec=demo   %F\n"
            "\n"
            "[Desktop Action edit]\n"
            "Name=Edit\n"
            "Exec=demo --edit\n"
            "[X-Custom]\n"
            "Anything=goes"
        )

        parsed = h["parse_desktop_entry"](text)
        self.assertEqual(h["render_desktop_entry"](parsed), text)

    def test_round_trips_crlf_lines(self):
        h = _helper()
        text = (
            "# comment\r\n"
            "[Desktop Entry]\r\n"
            "Type=Application\r\n"
            "Name=Demo\r\n"
            "Exec=demo %F\r\n"
        )

        parsed = h["parse_desktop_entry"](text)
        self.assertEqual(h["render_desktop_entry"](parsed), text)

    def test_requires_main_group(self):
        h = _helper()
        with self.assertRaises(DesktopEntryError):
            h["parse_desktop_entry"](
                "[Desktop Action only]\nName=Only\nExec=demo\n"
            )

    def test_requires_type_application(self):
        h = _helper()
        base = "[Desktop Entry]\nName=Demo\nExec=demo\n"
        with self.assertRaises(DesktopEntryError):
            h["parse_desktop_entry"](base)

        with self.assertRaises(DesktopEntryError):
            h["parse_desktop_entry"](
                "[Desktop Entry]\nType=Link\nName=Demo\nExec=demo\n"
            )

    def test_requires_non_empty_name(self):
        h = _helper()
        for name_line in ("", "Name=\n", "Name=   \n", "Name[zh_CN]=Demo\n"):
            with self.subTest(name_line=name_line):
                text = (
                    "[Desktop Entry]\nType=Application\n"
                    + name_line
                    + "Exec=demo\n"
                )
                with self.assertRaises(DesktopEntryError):
                    h["parse_desktop_entry"](text)

    def test_requires_non_empty_exec(self):
        h = _helper()
        for exec_line in ("", "Exec=\n", "Exec=   \n"):
            with self.subTest(exec_line=exec_line):
                text = (
                    "[Desktop Entry]\nType=Application\nName=Demo\n"
                    + exec_line
                )
                with self.assertRaises(DesktopEntryError):
                    h["parse_desktop_entry"](text)

    def test_rejects_duplicate_keys_in_one_group(self):
        h = _helper()
        with self.assertRaises(DesktopEntryError):
            h["parse_desktop_entry"](
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Demo\n"
                "Name=Again\n"
                "Exec=demo\n"
            )
        with self.assertRaises(DesktopEntryError):
            h["parse_desktop_entry"](
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Demo\n"
                "Name[zh_CN]=一\n"
                "Name[zh_CN]=二\n"
                "Exec=demo\n"
            )
        with self.assertRaises(DesktopEntryError):
            h["parse_desktop_entry"](
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Demo\n"
                "Exec=demo\n"
                "[Desktop Action a]\n"
                "Exec=demo\n"
                "Exec=demo --again\n"
            )

    def test_allows_same_key_in_different_groups_and_localized_keys(self):
        h = _helper()
        parsed = h["parse_desktop_entry"](
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Demo\n"
            "Name[zh_CN]=演示\n"
            "Exec=demo\n"
            "[Desktop Action a]\n"
            "Exec=demo --a\n"
        )
        self.assertEqual(parsed["main"]["entries"]["Name"]["value"], "Demo")
        self.assertEqual(parsed["main"]["entries"]["Name[zh_CN]"]["value"], "演示")

    def test_rejects_structural_errors(self):
        h = _helper()
        bad_inputs = [
            "Type=Application\nName=Demo\nExec=demo\n",
            "[Desktop Entry]\nType=Application\nName=Demo\nnot a key value\nExec=demo\n",
            "[Desktop Entry\nType=Application\nName=Demo\nExec=demo\n",
            "[]\nType=Application\nName=Demo\nExec=demo\n",
            "[Desktop Entry]\nType=Application\nName=Demo\nExec=\"unterminated\n",
            "[Desktop Entry]\nType=Application\nName=Demo\nExec=demo\n[Desktop Entry]\n",
        ]
        for text in bad_inputs:
            with self.subTest(text=text):
                with self.assertRaises(DesktopEntryError):
                    h["parse_desktop_entry"](text)


class DesktopEntryEscapingTests(unittest.TestCase):
    def test_escape_and_unescape_value(self):
        h = _helper()
        raw = "a\\b\nc\td\re f"
        escaped = h["escape_value"](raw)
        self.assertEqual(escaped, r"a\\b\nc\td\re f")
        self.assertEqual(h["unescape_value"](escaped), raw)

    def test_unescape_space_and_unicode_round_trip(self):
        h = _helper()
        raw = "演示 程序"
        self.assertEqual(
            h["unescape_value"](h["escape_value"](raw)),
            raw,
        )
        self.assertEqual(h["unescape_value"](r"\s演示\s"), " 演示 ")

    def test_unescape_rejects_invalid_escape(self):
        h = _helper()
        with self.assertRaises(DesktopEntryError):
            h["unescape_value"]("bad\\q")
        with self.assertRaises(DesktopEntryError):
            h["unescape_value"]("trailing\\")

    def test_quote_exec_argument_with_spaces(self):
        h = _helper()
        quote = h["quote_exec_argument"]
        self.assertEqual(quote("simple"), "simple")
        self.assertEqual(quote(""), '""')
        self.assertEqual(quote("/opt/My App/app"), '"/opt/My App/app"')
        self.assertEqual(quote("a\"b`c$d\\e"), '"a\\"b\\`c\\$d\\\\e"')

    def test_quote_applies_desktop_entry_escaping_after_exec_quoting(self):
        h = _helper()
        value = h["encode_exec_value"](["/opt/A B/app", "%F"])
        self.assertEqual(value, '"/opt/A B/app" %F')
        self.assertEqual(h["decode_exec_value"](value), ["/opt/A B/app", "%F"])

        with_backslash = h["encode_exec_value"](["/opt/a\\b/app", "%U"])
        self.assertEqual(
            with_backslash,
            r'"/opt/a\\\\b/app" %U',
        )
        self.assertEqual(
            h["decode_exec_value"](with_backslash),
            ["/opt/a\\b/app", "%U"],
        )


class DesktopEntryRewritingTests(unittest.TestCase):
    def test_rewrite_exec_preserves_field_codes(self):
        h = _helper()
        new_value, changed = h["rewrite_exec_value"](
            "demo --file=%f %F %U %%",
            {"demo": "/opt/My App/demo"},
        )
        self.assertTrue(changed)
        self.assertEqual(new_value, '"/opt/My App/demo" --file=%f %F %U %%')
        self.assertEqual(
            h["decode_exec_value"](new_value),
            ["/opt/My App/demo", "--file=%f", "%F", "%U", "%%"],
        )

    def test_rewrite_exec_leaves_unmatched_value_untouched(self):
        h = _helper()
        original = "other   %F"
        new_value, changed = h["rewrite_exec_value"](
            original,
            {"demo": "/opt/demo"},
        )
        self.assertFalse(changed)
        self.assertEqual(new_value, original)

    def test_rewrite_value_with_map_escapes_replacement(self):
        h = _helper()
        new_value, changed = h["rewrite_value_with_map"](
            r"demo\s",
            {"demo": "/opt/My App/demo"},
        )
        self.assertFalse(changed)
        self.assertEqual(new_value, r"demo\s")

        new_value, changed = h["rewrite_value_with_map"](
            "demo",
            {"demo": "/opt/My App/demo"},
        )
        self.assertTrue(changed)
        self.assertEqual(new_value, "/opt/My App/demo")

        new_value, changed = h["rewrite_value_with_map"](
            "demo",
            {"demo": "a\\b"},
        )
        self.assertTrue(changed)
        self.assertEqual(new_value, r"a\\b")

    def test_rewrite_path_value_uses_mapper_and_escapes(self):
        h = _helper()

        def mapper(value):
            if value == "share/dir one":
                return "/opt/demo/share/dir one"
            return None

        new_value, changed = h["rewrite_path_value"]("share/dir one", mapper)
        self.assertTrue(changed)
        self.assertEqual(new_value, "/opt/demo/share/dir one")

        new_value, changed = h["rewrite_path_value"]("unmatched", mapper)
        self.assertFalse(changed)
        self.assertEqual(new_value, "unmatched")

    def test_rewrite_desktop_entry_only_rewrites_path_fields(self):
        h = _helper()
        text = (
            "# keep comment\n"
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Demo\n"
            "Name[zh_CN]=演示\n"
            "Comment=demo\n"
            "Exec=demo --file=%f %F\n"
            "TryExec=demo\n"
            "Path=bin\n"
            "Icon=demo\n"
            "X-Custom=keep me\n"
            "\n"
            "[Desktop Action edit]\n"
            "Name=Edit\n"
            "Exec=demo --edit %F\n"
            "TryExec=demo\n"
            "Path=bin\n"
            "Icon=demo\n"
            "\n"
            "[X-Other]\n"
            "Exec=demo\n"
            "Path=bin\n"
        )

        def path_mapper(value):
            if value in ("bin", "share/icons"):
                return "/opt/demo/" + value
            return None

        def icon_mapper(value):
            if value == "demo":
                return "ruyi-demo-icon"
            return None

        parsed = h["parse_desktop_entry"](text)
        changed = h["rewrite_desktop_entry"](
            parsed,
            {"demo": "/opt/My App/demo"},
            path_mapper,
            icon_mapper,
        )
        self.assertEqual(changed, 8)

        expected = (
            "# keep comment\n"
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Demo\n"
            "Name[zh_CN]=演示\n"
            "Comment=demo\n"
            'Exec="/opt/My App/demo" --file=%f %F\n'
            "TryExec=/opt/My App/demo\n"
            "Path=/opt/demo/bin\n"
            "Icon=ruyi-demo-icon\n"
            "X-Custom=keep me\n"
            "\n"
            "[Desktop Action edit]\n"
            "Name=Edit\n"
            'Exec="/opt/My App/demo" --edit %F\n'
            "TryExec=/opt/My App/demo\n"
            "Path=/opt/demo/bin\n"
            "Icon=ruyi-demo-icon\n"
            "\n"
            "[X-Other]\n"
            "Exec=demo\n"
            "Path=bin\n"
        )
        self.assertEqual(h["render_desktop_entry"](parsed), expected)

    def test_rewrite_preserves_line_endings_and_missing_final_newline(self):
        h = _helper()
        text = (
            "# comment\r\n"
            "[Desktop Entry]\r\n"
            "Type=Application\r\n"
            "Name=Demo\r\n"
            "Exec=demo %F\r\n"
            "Icon=demo"
        )
        parsed = h["parse_desktop_entry"](text)
        changed = h["rewrite_desktop_entry"](
            parsed,
            {"demo": "/opt/App/demo"},
            None,
            lambda value: "ruyi-demo" if value == "demo" else None,
        )
        self.assertEqual(changed, 2)
        self.assertEqual(
            h["render_desktop_entry"](parsed),
            (
                "# comment\r\n"
                "[Desktop Entry]\r\n"
                "Type=Application\r\n"
                "Name=Demo\r\n"
                "Exec=/opt/App/demo %F\r\n"
                "Icon=ruyi-demo"
            ),
        )


if __name__ == "__main__":
    unittest.main()
