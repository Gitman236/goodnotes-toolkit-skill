"""Synthetic geometry and render tests. Never include real notebook data."""
import contextlib
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import goodnotes_toolkit as gn
import goodnotes_render as gr
from test_toolkit import archive_members, apple_raw, make_archive, write_archive


def tpl_payload(fmt, body):
    data = b"tpl\0" + b"\0" * 4 + fmt.encode("ascii") + b"\0" + body
    return data[:4] + struct.pack("<I", len(data)) + data[8:]


def outline_payload(operations=(0, 2, 6, 2, 6), moves=(10, 10), curves=(20, 10, 30, 20, 30, 30, 30, 40, 20, 50, 10, 10)):
    # Synthetic geometry, not a serialized real user's stroke.
    arrays = [(), (), (), (len(operations),) if operations else (), operations, moves, (), curves, (), ()]
    body = struct.pack("<H", 2)
    for kind, array in zip("vuuvvuuuuv", arrays):
        body += struct.pack("<I", len(array))
        body += struct.pack(f"<{len(array)}{'H' if kind == 'v' else 'f'}", *array)
    return tpl_payload(gr.OUTLINE_FORMAT, body)


def empty_payload():
    return tpl_payload(gr.EMPTY_FORMAT, struct.pack("<HIIIIHI", 2, 0, 0, 0, 0, 1, 0))


def stroke_object(payload):
    rgba = gn.encode([(field, 5, struct.pack("<f", value)) for field, value in enumerate((0.25, 0.5, 0.75, 1.0), 1)])
    return gn.encode([(2, 2, apple_raw(payload)), (4, 2, rgba)])


class GeometryTests(unittest.TestCase):
    def test_observed_marker_continuity_and_rgba(self):
        path, fmt = gr.decode_tpl_path(outline_payload())
        self.assertEqual(fmt, gr.OUTLINE_FORMAT)
        self.assertEqual(path, "M 10.000 10.000 C 20.000 10.000 30.000 20.000 30.000 30.000 C 30.000 40.000 20.000 50.000 10.000 10.000 Z")
        self.assertEqual(gr.stroke_color(stroke_object(outline_payload())), ("#4080bf", 1.0))

    def test_empty_layouts_and_unsupported_or_damaged_payloads(self):
        self.assertEqual(gr.decode_tpl_path(outline_payload((), (), ())), ("", gr.OUTLINE_FORMAT))
        self.assertEqual(gr.decode_tpl_path(empty_payload()), ("", gr.EMPTY_FORMAT))
        bad_payloads = [b"tpl\0", outline_payload()[:-1], tpl_payload("vA(i)", b"\0" * 6),
                        outline_payload((0, 9), (10, 10), ()),
                        outline_payload((0, 2), (float("nan"), 10), (20, 10, 30, 20, 30, 30)),
                        tpl_payload(gr.EMPTY_FORMAT, struct.pack("<HIIIIHI", 2, 0, 0, 0, 0, 1, 1))]
        for raw in bad_payloads:
            with self.subTest(raw=raw[:12]), self.assertRaises(ValueError):
                gr.decode_tpl_path(raw)


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        original = self.root / "original.goodnotes"
        make_archive(original)
        self.members = archive_members(original)
        self.members["schema.pb"] = gn.encode([(1, 0, 31)])
        events, page_id = [], None
        layer_index = 0
        for record in gn.frames(self.members["index.events.pb"]):
            kind = gn.kind(record)
            payload = gn.body(record)
            if kind == 2 and page_id is None:
                page_id = gn.get(payload, 2)
            if kind == 54:
                layer_index += 1
                # Two distinct notebook layer records use the same PDF template page.
                payload = gn.putpath(payload, [3, 1], page_id)
                payload = gn.putpath(payload, [4, 1], f"synthetic-{layer_index}".encode())
                record = gn.put(record, 54, payload)
            events.append(record)
        self.members["index.events.pb"] = gn.framed(events)
        for name in self.members:
            if name.startswith("notes/"):
                objects = gn.encode([(7, 2, stroke_object(outline_payload())), (7, 2, stroke_object(empty_payload()))])
                self.members[name] = gn.framed([objects]) + self.members[name]
        self.source = write_archive(self.root / "schema31.goodnotes", self.members)

    def tearDown(self):
        self.tmp.cleanup()

    def test_cli_renders_pdf_background_and_png_for_selected_layer(self):
        before = gn.digest_file(self.source)
        output = self.root / "selected"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(gn.main(["render", str(self.source), "--out-dir", str(output),
                                      "--sort-key", "synthetic-2", "--scale", "1"]), 0)
        self.assertEqual(gn.digest_file(self.source), before)
        report = json.loads((output / "render.json").read_text(encoding="utf8"))
        self.assertEqual(report["schema_marker"], 31)
        self.assertFalse(report["final_visible_state_reconstructed"])
        self.assertEqual(report["selected_layers"], 1)
        layer = report["layers"][0]
        self.assertEqual(layer["sort_key"], "synthetic-2")
        self.assertIsNone(layer["notebook_page"])
        self.assertEqual(layer["pdf_page"], 1)
        self.assertEqual(layer["display_size"], {"width": 600.0, "height": 800.0})
        self.assertEqual(layer["background_status"], "embedded-pdf")
        self.assertEqual(layer["decoded_stroke_records"], 2)
        self.assertEqual(layer["rendered_nonempty_paths"], 1)
        self.assertEqual(layer["empty_geometry_records"], 1)
        self.assertEqual(layer["typed_text_records_not_rendered"], 1)
        self.assertEqual(layer["status"], "partial")
        svg = (output / layer["files"]["svg"]).read_text(encoding="utf8")
        self.assertIn("data:image/png;base64,", svg)
        self.assertIn('fill="#4080bf"', svg)
        png = (output / layer["files"]["png"]).read_bytes()
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack_from(">II", png, 16), (600, 800))

    def test_svg_ink_only_can_render_distinct_layers_without_pymupdf(self):
        with patch.object(gr, "load_pymupdf", side_effect=AssertionError("unneeded dependency")), gn.open_archive(self.source) as archive:
            report = gr.render(archive, self.root / "ink", output_format="svg", ink_only=True)
        self.assertEqual(report["layers_rendered"], 2)
        a, b = report["layers"]
        self.assertEqual(a["page_id"], b["page_id"])
        self.assertNotEqual(a["layer_id"], b["layer_id"])
        self.assertNotEqual(a["files"], b["files"])
        for row in (a, b):
            self.assertEqual(row["background_status"], "ink-only-requested")
            self.assertNotIn("data:image/png", (self.root / "ink" / row["files"]["svg"]).read_text(encoding="utf8"))

    def test_damaged_stroke_is_reported_without_hiding_valid_paths(self):
        name = next(name for name in self.members if name.startswith("notes/"))
        bad = stroke_object(tpl_payload("unsupported", b""))
        self.members[name] = gn.framed([gn.encode([(7, 2, bad)])]) + self.members[name]
        source = write_archive(self.root / "partial.goodnotes", self.members)
        with gn.open_archive(source) as archive:
            report = gr.render(archive, self.root / "partial", output_format="svg", ink_only=True)
        self.assertEqual(report["rendered_nonempty_paths"], 2)
        self.assertEqual(report["layers"][0]["status"], "partial")
        self.assertIn("Unsupported TPL format", report["layers"][0]["issues"][0]["issue"])

    def test_missing_size_and_selection_validation(self):
        with gn.open_archive(self.source) as archive:
            for key in ("missing",):
                with self.assertRaises(gn.FormatError):
                    gr.render(archive, self.root / "invalid-selection", sort_keys=[key])
            self.assertFalse((self.root / "invalid-selection").exists())
        events = []
        for record in gn.frames(self.members["index.events.pb"]):
            if gn.kind(record) == 2:
                payload = gn.encode([(f, w, v) for f, w, v in gn.fields(gn.body(record)) if f != 8])
                record = gn.put(record, 2, payload)
            events.append(record)
        self.members["index.events.pb"] = gn.framed(events)
        source = write_archive(self.root / "no-size.goodnotes", self.members)
        with contextlib.redirect_stdout(io.StringIO()):
            status = gn.main(["render", str(source), "--out-dir", str(self.root / "no-size"), "--format", "svg", "--ink-only"])
        self.assertEqual(status, 2)
        report = json.loads((self.root / "no-size" / "render.json").read_text(encoding="utf8"))
        self.assertEqual(report["layers_skipped"], 2)
        self.assertEqual(report["layers_rendered"], 0)

    def test_unreadable_pdf_and_blank_layer_are_reported(self):
        with gn.open_archive(self.source) as archive:
            binding = gn.inspect(archive)["page_note_bindings"][0]
        self.members[binding["notes_member"]] = b""
        self.members[binding["attachment_member"]] = b"%PDF-damaged"
        source = write_archive(self.root / "blank-damaged-pdf.goodnotes", self.members)
        with gn.open_archive(source) as archive:
            report = gr.render(archive, self.root / "blank-damaged-pdf", layer_ids=[binding["layer_id"]],
                               output_format="svg")
        self.assertEqual(report["layers_rendered"], 1)
        self.assertEqual(report["rendered_nonempty_paths"], 0)
        self.assertEqual(report["layers"][0]["background_status"], "unavailable-white-preview")
        self.assertEqual(report["layers"][0]["status"], "partial")
        self.assertTrue(report["layers"][0]["issues"])

    def test_output_collision_scope_and_pixel_limit(self):
        with gn.open_archive(self.source) as archive:
            with self.assertRaises(gn.FormatError):
                gr.render(archive, self.root, output_format="svg", ink_only=True)
            report = gr.render(archive, self.root / "huge", output_format="svg", ink_only=True, scale=1000)
        self.assertEqual(report["layers_skipped"], 2)
        self.assertIn("pixel limit", report["layers"][0]["issues"][0]["issue"])


if __name__ == "__main__":
    unittest.main()
