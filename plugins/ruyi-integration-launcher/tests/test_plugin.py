import builtins
import pathlib
from types import SimpleNamespace
import unittest

_PLUGIN_DIR = pathlib.Path(__file__).resolve().parent.parent
_HELPERS_DIR = _PLUGIN_DIR.parent


class LauncherPluginError(ValueError):
    pass


def _fail(*args):
    raise LauncherPluginError("".join(str(arg) for arg in args))


def _load_desktop_entry_helper():
    source_path = _HELPERS_DIR / "internal-xdg-desktop-format" / "mod.star"
    namespace = {
        "__builtins__": builtins,
        "fail": _fail,
    }
    exec(
        compile(source_path.read_text(encoding="utf-8"), str(source_path), "exec"),
        namespace,
    )
    return namespace


class _FakeJinja2:
    def __init__(self, base_context):
        self.base_context = dict(base_context)
        self.templates = []

    def render(self, template, context=None, filters=None):
        self.templates.append(template)
        values = dict(self.base_context)
        if context:
            values.update(context)
        rendered = template
        for key, value in values.items():
            rendered = rendered.replace("{{ " + key + " }}", str(value))
        if "{{" in rendered or "{%" in rendered:
            raise LauncherPluginError("unresolved template expression")
        return rendered


class _FakeHostAPI:
    def __init__(self, base_context):
        self.jinja2 = _FakeJinja2(base_context)

    def has_feature(self, feature):
        return feature == "jinja2-v1"


def _load_plugin_under_test(base_context=None):
    host_api = _FakeHostAPI(base_context or {})
    helper = _load_desktop_entry_helper()
    module_namespace = {}

    def load_stmt(spec, *values_to_bind, **renamed_values):
        if spec != "ruyi-plugin://internal-xdg-desktop-format":
            raise AssertionError("unexpected load target: " + spec)
        for name in values_to_bind:
            module_namespace[name] = helper[name]
        for dst_name, src_name in renamed_values.items():
            module_namespace[dst_name] = helper[src_name]

    def ruyi_plugin_rev(rev):
        if rev != 1:
            raise LauncherPluginError("unsupported ruyi plugin revision")
        return host_api

    module_namespace.update(
        {
            "__builtins__": builtins,
            "fail": _fail,
            "load": load_stmt,
            "ruyi_plugin_rev": ruyi_plugin_rev,
        }
    )
    mod_path = _PLUGIN_DIR / "mod.star"
    exec(
        compile(mod_path.read_text(encoding="utf-8"), str(mod_path), "exec"),
        module_namespace,
    )
    return module_namespace["generate_integration_v1"], host_api


class _FakeSource:
    def __init__(self, relative_path, content, origin="sidecar"):
        self.relative_path = relative_path
        self.origin = origin
        self._content = content

    def read_text(self):
        if isinstance(self._content, bytes):
            return self._content.decode("utf-8")
        return self._content

    def read_bytes(self):
        if isinstance(self._content, bytes):
            return self._content
        return self._content.encode("utf-8")


def _encode_component(value):
    encoded = []
    for byte in value.encode("utf-8"):
        if 0x61 <= byte <= 0x7A or 0x30 <= byte <= 0x39:
            encoded.append(chr(byte))
        else:
            encoded.append("_%02x" % byte)
    return "".join(encoded)


class _FakeCtx:
    hook_id = "desktop"
    plugin_id = "ruyi-integration-launcher"
    kind = "launcher"

    def __init__(
        self,
        params,
        sources,
        commands=None,
        category="dev-tools",
        package_name="demo-app",
        version="1.0.0",
        host="riscv64-unknown-linux-gnu",
        root="/opt/demo",
    ):
        self.params = params
        self._sources = dict(sources)
        self.commands = dict(commands or {})
        self.package = SimpleNamespace(
            category=category,
            name=package_name,
            version=version,
            host=host,
            root=root,
        )
        self.resolve_source_calls = []
        self.file_calls = []

    def resolve_source(self, path_or_paths):
        self.resolve_source_calls.append(path_or_paths)
        if isinstance(path_or_paths, str):
            candidates = [path_or_paths]
        else:
            candidates = list(path_or_paths)
        for candidate in candidates:
            if candidate in self._sources:
                value = self._sources[candidate]
                if isinstance(value, _FakeSource):
                    return value
                return _FakeSource(candidate, value)
        raise FileNotFoundError(
            "integration source not found: "
            + ", ".join(repr(candidate) for candidate in candidates)
        )

    def resource_id(self, name):
        if not name:
            raise ValueError("integration name must not be empty")
        components = (
            self.package.category,
            self.package.name,
            self.hook_id,
            name,
        )
        return "ruyi-" + "-".join(
            _encode_component(component) for component in components
        )

    def file(self, base, relative_path, content, executable=False):
        spec = SimpleNamespace(
            hook_id=self.hook_id,
            kind=self.kind,
            logical_key=relative_path,
            base=base,
            relative_path=relative_path,
            content=content,
            executable=executable,
        )
        self.file_calls.append(spec)
        return spec

    def symlink(self, base, relative_path, target):
        raise NotImplementedError


class LauncherPluginDesktopOutputTests(unittest.TestCase):
    def test_generates_valid_desktop_at_resource_id_destination(self):
        source = (
            "# comment\n"
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Demo\n"
            "Name[zh_CN]=演示\n"
            "Exec=demo %F\n"
            "X-Custom=keep\n"
        )
        ctx = _FakeCtx(
            {"path": "share/applications/demo.desktop"},
            {"share/applications/demo.desktop": source},
        )
        generate, host_api = _load_plugin_under_test()

        outputs = generate(ctx)

        self.assertEqual(ctx.resolve_source_calls, ["share/applications/demo.desktop"])
        self.assertEqual(host_api.jinja2.templates, [])
        self.assertEqual(len(outputs), 1)
        output = outputs[0]
        self.assertIs(output, ctx.file_calls[0])
        self.assertEqual(output.base, "data_home")
        self.assertEqual(
            output.relative_path,
            "applications/ruyi-dev_2dtools-demo_2dapp-desktop-demo.desktop",
        )
        self.assertEqual(output.content, source)
        self.assertFalse(output.executable)

    def test_path_list_selects_first_existing_source_and_its_logical_key(self):
        source = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Fallback\n"
            "Exec=demo\n"
        )
        path_candidates = ["missing/primary.desktop", "fallback/second.desktop"]
        ctx = _FakeCtx(
            {"path": path_candidates},
            {"fallback/second.desktop": source},
        )
        generate, _ = _load_plugin_under_test()

        outputs = generate(ctx)

        self.assertEqual(ctx.resolve_source_calls, [path_candidates])
        self.assertEqual(len(outputs), 1)
        self.assertEqual(
            outputs[0].relative_path,
            "applications/ruyi-dev_2dtools-demo_2dapp-desktop-second.desktop",
        )
        self.assertEqual(outputs[0].content, source)

    def test_rewrites_exec_and_tryexec_command_paths(self):
        source = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Demo\n"
            "Exec=demo --flag %F\n"
            "TryExec=demo\n"
            "\n"
            "[Desktop Action edit]\n"
            "Name=Edit\n"
            "Exec=demo --edit %U\n"
            "TryExec=demo\n"
            "\n"
            "[Desktop Action other]\n"
            "Name=Other\n"
            "Exec=other --keep %F\n"
            "TryExec=other\n"
            "\n"
            "[X-Other]\n"
            "Exec=demo\n"
        )
        ctx = _FakeCtx(
            {"path": "demo.desktop"},
            {"demo.desktop": source},
            commands={"demo": "/opt/My App/bin/demo"},
        )
        generate, _ = _load_plugin_under_test()

        outputs = generate(ctx)

        expected = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Demo\n"
            'Exec="/opt/My App/bin/demo" --flag %F\n'
            "TryExec=/opt/My App/bin/demo\n"
            "\n"
            "[Desktop Action edit]\n"
            "Name=Edit\n"
            'Exec="/opt/My App/bin/demo" --edit %U\n'
            "TryExec=/opt/My App/bin/demo\n"
            "\n"
            "[Desktop Action other]\n"
            "Name=Other\n"
            "Exec=other --keep %F\n"
            "TryExec=other\n"
            "\n"
            "[X-Other]\n"
            "Exec=demo\n"
        )
        self.assertEqual(outputs[0].content, expected)

    def test_rewrites_path_icon_and_tryexec_values(self):
        source = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Demo\n"
            "Exec=demo\n"
            "TryExec=demo\n"
            "Path=share/demo\n"
            "Icon=share/icons/hicolor/scalable/apps/demo.svg\n"
            "\n"
            "[Desktop Action edit]\n"
            "Name=Edit\n"
            "Exec=demo --edit\n"
            "TryExec=demo\n"
            "Path=share/demo\n"
            "Icon=system-demo\n"
            "\n"
            "[Desktop Action escaping]\n"
            "Name=Escaping\n"
            "Exec=demo --escaping\n"
            "Path=../escape\n"
            "Icon=../escape.svg\n"
        )
        ctx = _FakeCtx(
            {"path": "demo.desktop"},
            {"demo.desktop": source},
            commands={"demo": "/opt/demo app/bin/demo"},
            root="/opt/demo app",
        )
        generate, _ = _load_plugin_under_test()

        outputs = generate(ctx)

        expected = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Demo\n"
            'Exec="/opt/demo app/bin/demo"\n'
            "TryExec=/opt/demo app/bin/demo\n"
            "Path=/opt/demo app/share/demo\n"
            "Icon=/opt/demo app/share/icons/hicolor/scalable/apps/demo.svg\n"
            "\n"
            "[Desktop Action edit]\n"
            "Name=Edit\n"
            'Exec="/opt/demo app/bin/demo" --edit\n'
            "TryExec=/opt/demo app/bin/demo\n"
            "Path=/opt/demo app/share/demo\n"
            "Icon=system-demo\n"
            "\n"
            "[Desktop Action escaping]\n"
            "Name=Escaping\n"
            'Exec="/opt/demo app/bin/demo" --escaping\n'
            "Path=../escape\n"
            "Icon=../escape.svg\n"
        )
        self.assertEqual(outputs[0].content, expected)

    def test_renders_desktop_jinja_source_before_parsing(self):
        template = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name={{ greeting }}\n"
            "Exec=demo\n"
            "Path=share/demo\n"
        )
        ctx = _FakeCtx(
            {"path": "share/applications/demo.desktop.jinja"},
            {"share/applications/demo.desktop.jinja": template},
            root="/opt/demo",
        )
        generate, host_api = _load_plugin_under_test({"greeting": "Rendered"})

        outputs = generate(ctx)

        self.assertEqual(host_api.jinja2.templates, [template])
        self.assertEqual(
            outputs[0].relative_path,
            "applications/ruyi-dev_2dtools-demo_2dapp-desktop-demo.desktop",
        )
        self.assertEqual(
            outputs[0].content,
            (
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Rendered\n"
                "Exec=demo\n"
                "Path=/opt/demo/share/demo\n"
            ),
        )

    def test_rejects_malformed_desktop_entries(self):
        bad_sources = {
            "missing-group": "Type=Application\nName=Demo\nExec=demo\n",
            "wrong-type": (
                "[Desktop Entry]\nType=Link\nName=Demo\nExec=demo\n"
            ),
            "missing-name": (
                "[Desktop Entry]\nType=Application\nExec=demo\n"
            ),
            "missing-exec": (
                "[Desktop Entry]\nType=Application\nName=Demo\n"
            ),
            "duplicate-key": (
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Demo\n"
                "Name=Again\n"
                "Exec=demo\n"
            ),
            "bad-exec-quote": (
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Demo\n"
                'Exec="unterminated\n'
            ),
        }
        for label, source in bad_sources.items():
            with self.subTest(label=label):
                ctx = _FakeCtx({"path": "demo.desktop"}, {"demo.desktop": source})
                generate, _ = _load_plugin_under_test()
                with self.assertRaises(LauncherPluginError) as cm:
                    generate(ctx)
                self.assertIn("demo.desktop", str(cm.exception))

    def test_rejects_invalid_params(self):
        bad_params = [
            {},
            {"path": None},
            {"path": 123},
            {"path": ""},
            {"path": []},
            {"path": ["demo.desktop", ""]},
            {"path": ["demo.desktop", 42]},
        ]
        for params in bad_params:
            with self.subTest(params=params):
                ctx = _FakeCtx(params, {"demo.desktop": "unused"})
                generate, _ = _load_plugin_under_test()
                with self.assertRaises(LauncherPluginError):
                    generate(ctx)
                self.assertEqual(ctx.resolve_source_calls, [])

    def test_rejects_source_with_unexpected_suffix_or_empty_logical_key(self):
        for path in (
            "share/applications/demo.txt",
            "share/applications/.desktop",
            "share/applications/.desktop.jinja",
        ):
            with self.subTest(path=path):
                ctx = _FakeCtx(
                    {"path": path},
                    {path: "[Desktop Entry]\nType=Application\nName=Demo\nExec=demo\n"},
                )
                generate, _ = _load_plugin_under_test()
                with self.assertRaises(LauncherPluginError):
                    generate(ctx)


_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_VALID_SVG = (
    b'<?xml version="1.0" encoding="UTF-8"?>\n'
    b"<!-- icon -->\n"
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"></svg>\n'
)


def _desktop_source(extra_lines=""):
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Demo\n"
        "Exec=demo\n"
        + extra_lines
    )


def _output_by_path(outputs, relative_path):
    matches = [output for output in outputs if output.relative_path == relative_path]
    if len(matches) != 1:
        raise AssertionError(
            "expected one output for " + relative_path + ", got "
            + repr([output.relative_path for output in outputs])
        )
    return matches[0]


class LauncherPluginIconTests(unittest.TestCase):
    def test_publishes_icons_with_multiple_sizes_and_candidate_lists(self):
        desktop_path = "share/applications/demo.desktop"
        svg_path = "share/icons/hicolor/scalable/apps/demo.svg"
        png_candidates = [
            "share/icons/hicolor/missing/demo.png",
            "share/icons/hicolor/128x128/apps/demo.png",
        ]
        png_path = png_candidates[1]
        png_content = _PNG_SIGNATURE + b"IHDR"
        ctx = _FakeCtx(
            {
                "path": desktop_path,
                "icons": [svg_path, png_candidates],
            },
            {
                desktop_path: _desktop_source("Icon=demo\n"),
                svg_path: _VALID_SVG,
                png_path: png_content,
            },
            root="/opt/demo",
        )
        generate, _ = _load_plugin_under_test()

        outputs = generate(ctx)

        self.assertEqual(
            ctx.resolve_source_calls,
            [desktop_path, svg_path, png_candidates],
        )
        resource_id = "ruyi-dev_2dtools-demo_2dapp-desktop-demo"
        desktop = _output_by_path(
            outputs,
            "applications/ruyi-dev_2dtools-demo_2dapp-desktop-demo.desktop",
        )
        self.assertIn("Icon=" + resource_id + "\n", desktop.content)
        self.assertEqual(desktop.base, "data_home")
        self.assertFalse(desktop.executable)

        svg_output = _output_by_path(
            outputs,
            "icons/hicolor/scalable/apps/" + resource_id + ".svg",
        )
        self.assertEqual(svg_output.base, "data_home")
        self.assertEqual(svg_output.content, _VALID_SVG)
        self.assertFalse(svg_output.executable)

        png_output = _output_by_path(
            outputs,
            "icons/hicolor/128x128/apps/" + resource_id + ".png",
        )
        self.assertEqual(png_output.base, "data_home")
        self.assertEqual(png_output.content, png_content)
        self.assertFalse(png_output.executable)
        self.assertEqual(len(outputs), 3)
        self.assertEqual(len(ctx.file_calls), 3)

    def test_rewrites_matching_icon_path_to_resource_id_icon_name(self):
        desktop_path = "demo.desktop"
        icon_path = "share/icons/hicolor/256x256/apps/my-app.png"
        ctx = _FakeCtx(
            {
                "path": desktop_path,
                "icons": [icon_path],
            },
            {
                desktop_path: _desktop_source("Icon=" + icon_path + "\n"),
                icon_path: _PNG_SIGNATURE + b"data",
            },
        )
        generate, _ = _load_plugin_under_test()

        outputs = generate(ctx)

        resource_id = "ruyi-dev_2dtools-demo_2dapp-desktop-my_2dapp"
        desktop = _output_by_path(
            outputs,
            "applications/ruyi-dev_2dtools-demo_2dapp-desktop-demo.desktop",
        )
        self.assertIn("Icon=" + resource_id + "\n", desktop.content)
        _output_by_path(
            outputs,
            "icons/hicolor/256x256/apps/" + resource_id + ".png",
        )

    def test_falls_back_to_package_root_absolute_path_for_unmatched_icon(self):
        desktop_path = "demo.desktop"
        selected_path = "share/icons/hicolor/scalable/apps/other.svg"
        local_icon = "share/icons/hicolor/scalable/apps/demo.svg"
        ctx = _FakeCtx(
            {
                "path": desktop_path,
                "icons": [selected_path],
            },
            {
                desktop_path: (
                    _desktop_source(
                        "Icon=" + local_icon + "\n"
                    )
                ),
                selected_path: _VALID_SVG,
            },
            root="/opt/demo app",
        )
        generate, _ = _load_plugin_under_test()

        outputs = generate(ctx)

        desktop = _output_by_path(
            outputs,
            "applications/ruyi-dev_2dtools-demo_2dapp-desktop-demo.desktop",
        )
        self.assertIn(
            "Icon=/opt/demo app/" + local_icon + "\n",
            desktop.content,
        )
        self.assertEqual(len(outputs), 2)
        self.assertEqual(
            sorted(output.relative_path for output in outputs),
            sorted([
                "applications/ruyi-dev_2dtools-demo_2dapp-desktop-demo.desktop",
                "icons/hicolor/scalable/apps/"
                "ruyi-dev_2dtools-demo_2dapp-desktop-other.svg",
            ]),
        )

    def test_preserves_non_local_icon_names(self):
        desktop_path = "demo.desktop"
        icon_path = "share/icons/hicolor/scalable/apps/demo.svg"
        ctx = _FakeCtx(
            {
                "path": desktop_path,
                "icons": [icon_path],
            },
            {
                desktop_path: _desktop_source("Icon=system-demo\n"),
                icon_path: _VALID_SVG,
            },
        )
        generate, _ = _load_plugin_under_test()

        outputs = generate(ctx)

        desktop = _output_by_path(
            outputs,
            "applications/ruyi-dev_2dtools-demo_2dapp-desktop-demo.desktop",
        )
        self.assertIn("Icon=system-demo\n", desktop.content)

    def test_rejects_invalid_icon_content(self):
        bad_icons = [
            (
                "share/icons/hicolor/16x16/apps/demo.png",
                b"not a png",
            ),
            (
                "share/icons/hicolor/scalable/apps/demo.svg",
                b"<html><body>not svg</body></html>",
            ),
            (
                "share/icons/hicolor/scalable/apps/demo.svg",
                b"<svgicon></svgicon>",
            ),
            (
                "share/icons/hicolor/scalable/apps/demo.svg",
                b"<!-- unterminated",
            ),
        ]
        for icon_path, content in bad_icons:
            with self.subTest(icon_path=icon_path, content=content):
                ctx = _FakeCtx(
                    {"path": "demo.desktop", "icons": [icon_path]},
                    {
                        "demo.desktop": _desktop_source("Icon=demo\n"),
                        icon_path: content,
                    },
                )
                generate, _ = _load_plugin_under_test()
                with self.assertRaises(LauncherPluginError):
                    generate(ctx)
                self.assertEqual(ctx.file_calls, [])

    def test_rejects_invalid_icon_params(self):
        bad_icons_values = [
            None,
            123,
            "share/icons/hicolor/scalable/apps/demo.svg",
            [],
            [""],
            [123],
            [[]],
            [["share/icons/hicolor/scalable/apps/demo.svg", ""]],
            [["share/icons/hicolor/scalable/apps/demo.svg", 42]],
        ]
        for icons in bad_icons_values:
            with self.subTest(icons=icons):
                ctx = _FakeCtx(
                    {"path": "demo.desktop", "icons": icons},
                    {"demo.desktop": _desktop_source()},
                )
                generate, _ = _load_plugin_under_test()
                with self.assertRaises(LauncherPluginError):
                    generate(ctx)
                self.assertEqual(ctx.resolve_source_calls, [])

    def test_rejects_icons_outside_hicolor_layout_or_format(self):
        bad_paths = [
            "share/icons/apps/demo.svg",
            "share/icons/hicolor/scalable/demo.svg",
            "share/icons/hicolor/scalable/apps/extra/demo.svg",
            "share/icons/hicolor/scalable/apps/demo.txt",
            "share/icons/hicolor/scalable/apps/.svg",
            "share/icons/hicolor/./apps/demo.svg",
        ]
        for icon_path in bad_paths:
            with self.subTest(icon_path=icon_path):
                ctx = _FakeCtx(
                    {"path": "demo.desktop", "icons": [icon_path]},
                    {
                        "demo.desktop": _desktop_source("Icon=demo\n"),
                        icon_path: _VALID_SVG,
                    },
                )
                generate, _ = _load_plugin_under_test()
                with self.assertRaises(LauncherPluginError):
                    generate(ctx)
                self.assertEqual(ctx.file_calls, [])


if __name__ == "__main__":
    unittest.main()
