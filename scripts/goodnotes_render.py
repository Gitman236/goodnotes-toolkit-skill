"""Read-only experimental rendering of observed Goodnotes TPL ink geometry."""
from __future__ import annotations

import base64
import collections
import contextlib
import functools
import math
from pathlib import Path
import re
import struct

import goodnotes_toolkit as gn


# These exact layouts were observed in locally rendered schema-31 note records.
OUTLINE_FORMAT = "vA(v)A(u)A(u)A(v)A(v)A(u)A(u)A(u)A(u)A(v)"
EMPTY_FORMAT = "vuA(v)A(S(uu))A(S(uuuu))vA(f)"
MAX_RENDER_PIXELS = 32_000_000


def number(value):
    gn.require(math.isfinite(value), "Non-finite TPL coordinate")
    return f"{value:.3f}"


def decode_tpl_path(data):
    """Return SVG path commands for the exact observed TPL outline format.

    The marker interpretation is empirical: curves after marker 6 typically
    continue from the preceding endpoint. Close at the next move or end instead.
    Empty geometry is retained as an empty path; unsupported layouts fail closed.
    """
    gn.require(len(data) >= 9 and data[:4] == b"tpl\0", "Invalid TPL header")
    gn.require(struct.unpack_from("<I", data, 4)[0] == len(data), "TPL declared length mismatch")
    end = data.find(b"\0", 8)
    gn.require(end >= 8, "Missing TPL format terminator")
    fmt = data[8:end].decode("ascii")
    offset = end + 1
    if fmt == EMPTY_FORMAT:
        # An alternate layout was observed only with all geometry arrays empty.
        layout = struct.Struct("<HIIIIHI")
        gn.require(offset + layout.size == len(data), "Unverified alternate TPL geometry")
        gn.require(layout.unpack_from(data, offset) == (2, 0, 0, 0, 0, 1, 0),
                   "Unverified nonempty alternate TPL geometry")
        return "", fmt
    gn.require(fmt == OUTLINE_FORMAT, f"Unsupported TPL format: {fmt}")
    gn.require(offset + 2 <= len(data) and struct.unpack_from("<H", data, offset)[0] == 2,
               "Unexpected TPL outline variant")
    offset += 2
    arrays = []
    for index, item in enumerate(re.findall(r"A\([vu]\)", fmt)):
        kind = item[2]
        gn.require(offset + 4 <= len(data), "Missing TPL array length")
        count = struct.unpack_from("<I", data, offset)[0]
        offset += 4
        size = 2 if kind == "v" else 4
        gn.require(count <= (len(data) - offset) // size, "Truncated TPL array")
        # Only the command and geometry arrays are needed. Other arrays are
        # checked for length but do not carry established rendering semantics.
        if 3 <= index <= 7:
            arrays.append(struct.unpack_from(f"<{count}{'H' if kind == 'v' else 'f'}", data, offset))
        offset += count * size
    gn.require(offset == len(data), "TPL arrays do not consume the payload")
    parts, operations, moves, lines, curves = arrays
    counts = collections.Counter(operations)
    gn.require(sum(parts) == len(operations) and not (counts.keys() - {0, 1, 2, 6})
               and len(moves) == 2 * counts[0] and len(lines) == 2 * counts[1]
               and len(curves) == 6 * counts[2], "Inconsistent TPL path command and coordinate counts")
    gn.require(not operations or operations[0] == 0, "TPL path is missing its initial move")
    values = {0: iter(moves), 1: iter(lines), 2: iter(curves)}
    commands = []
    for op in operations:
        if op == 6:
            continue
        if op == 0 and commands:
            commands.append("Z")
        coordinates = " ".join(number(next(values[op])) for _ in range(6 if op == 2 else 2))
        commands.append({0: "M", 1: "L", 2: "C"}[op] + " " + coordinates)
    if commands:
        commands.append("Z")
    return " ".join(commands), fmt


def stroke_color(record):
    color = gn.get(record, 4)
    gn.require(isinstance(color, bytes), "Missing observed RGBA record")
    channels = {}
    for field, wire, value in gn.fields(color):
        if field in (1, 2, 3, 4):
            gn.require(wire == 5 and field not in channels, "Invalid RGBA field")
            channels[field] = struct.unpack("<f", value)[0]
    gn.require(all(field in channels and 0 <= channels[field] <= 1 for field in (1, 2, 3, 4)),
               "Unknown or out-of-range RGBA record")
    return "#" + "".join(f"{round(channels[field] * 255):02x}" for field in (1, 2, 3)), channels[4]


def render_note_paths(archive, member):
    shapes, issues = [], []
    formats, colors, field_counts = collections.Counter(), collections.Counter(), collections.Counter()
    decoded, empty, typed = 0, 0, 0
    for record_index, record in gn.readable_frames(archive, member, issues):
        try:
            fields = gn.fields(record)
        except gn.FormatError as exc:
            gn.report_issue(issues, member, exc, record_index=record_index)
            continue
        for field_index, (field, wire, value) in enumerate(fields):
            field_counts[field] += 1
            if field == 21:
                typed += 1
            if field != 7:
                continue
            try:
                gn.require(wire == 2, "Unexpected stroke field wire type")
                packed = gn.get(value, 2)
                gn.require(isinstance(packed, bytes), "Missing compressed stroke payload")
                raw, _ = gn.unpack_apple(packed)
                decoded += 1
                path, fmt = decode_tpl_path(raw)
                formats[fmt] += 1
                if not path:
                    empty += 1
                    continue
                color, opacity = stroke_color(value)
                colors[color] += 1
                shapes.append(f'<path d="{path}" fill="{color}" fill-opacity="{opacity:.4f}" fill-rule="nonzero"/>')
            except (ValueError, TypeError, struct.error) as exc:
                gn.report_issue(issues, member, exc, record_index=record_index, field_index=field_index)
    return shapes, {"decoded_stroke_records": decoded, "rendered_nonempty_paths": len(shapes),
                    "empty_geometry_records": empty, "tpl_formats": dict(formats), "colors": dict(colors),
                    "note_field_counts": dict(field_counts), "typed_text_records_not_rendered": typed,
                    "issues": issues}


def choose_layers(bindings, layer_ids, sort_keys):
    gn.require(not (layer_ids and sort_keys), "Choose either layer IDs or sort keys")
    if not layer_ids and not sort_keys:
        return bindings
    field, values = ("layer_id", layer_ids) if layer_ids else ("sort_key", sort_keys)
    chosen = []
    for value in values:
        matches = [row for row in bindings if row[field] == value]
        gn.require(len(matches) == 1, f"Unknown or ambiguous {field}: {value}")
        gn.require(matches[0] not in chosen, f"Duplicate layer selection: {value}")
        chosen.append(matches[0])
    return chosen


def load_pymupdf():
    try:
        import pymupdf
    except ImportError as exc:
        raise gn.FormatError("PDF backgrounds and PNG output require PyMuPDF; install requirements-render.txt") from exc
    return pymupdf


def canvas_size(width, height, scale):
    gn.require(all(math.isfinite(v) and v > 0 for v in (width, height, scale)), "Invalid render dimensions or scale")
    scaled_width, scaled_height = width * scale, height * scale
    gn.require(math.isfinite(scaled_width) and math.isfinite(scaled_height)
               and math.ceil(scaled_width) * math.ceil(scaled_height) <= MAX_RENDER_PIXELS,
               "Render exceeds the 32-million-pixel limit; lower --scale")
    return scaled_width, scaled_height


def make_svg(width, height, paths, background=None):
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
             f'width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
             f'<rect width="{width}" height="{height}" fill="white"/>']
    if background:
        parts.append(f'<image x="0" y="0" width="{width}" height="{height}" preserveAspectRatio="none" '
                     f'xlink:href="data:image/png;base64,{base64.b64encode(background).decode("ascii")}"/>')
    parts.extend(paths)
    return ("\n".join(parts) + "\n</svg>").encode("utf-8")


def render_png(pymupdf, svg, width, height):
    with pymupdf.open(stream=svg, filetype="svg") as doc:
        page = doc[0]
        scale = pymupdf.Matrix(width / page.rect.width, height / page.rect.height)
        return page.get_pixmap(matrix=scale, alpha=False).tobytes("png")


def render(archive, directory, *, layer_ids=None, sort_keys=None, output_format="both", scale=2.0, ink_only=False):
    """Produce independent layer previews and a machine-readable render report."""
    root = Path(directory)
    gn.require(not root.exists(), "Rendering requires a new output directory")
    gn.require(output_format in ("svg", "png", "both"), "Unknown output format")
    gn.require(math.isfinite(scale) and scale > 0, "Scale must be finite and positive")
    inspection = gn.inspect(archive)
    bindings = choose_layers(inspection["page_note_bindings"], layer_ids, sort_keys)
    gn.require(bindings, "No identifiable note layers found")
    pages = {page["page_id"]: page for page in inspection["page_records"]}
    needs_pdf = not ink_only and any(row["notes_member"] and row["attachment_member"] and row["pdf_page"]
                                     and pages.get(row["page_id"], {}).get("display_size") for row in bindings)
    pymupdf = load_pymupdf() if needs_pdf or output_format != "svg" else None
    root.mkdir(parents=True)
    layers = []
    with contextlib.ExitStack() as stack:
        documents = {}

        @functools.lru_cache(maxsize=4)
        def background_png(member, number, width, height):
            if member not in documents:
                documents[member] = stack.enter_context(pymupdf.open(stream=archive.read(member), filetype="pdf"))
            document = documents[member]
            gn.require(1 <= number <= len(document), "Background PDF page is out of range")
            page = document[number - 1]
            matrix = pymupdf.Matrix(width / page.rect.width, height / page.rect.height)
            return page.get_pixmap(matrix=matrix, alpha=False).tobytes("png")

        for index, binding in enumerate(bindings, 1):
            page = pages.get(binding["page_id"], {})
            member = binding["notes_member"]
            size = page.get("display_size")
            row = {**binding, "display_size": size, "status": "skipped", "files": {}, "issues": []}
            layers.append(row)
            if not member or not size:
                row["issues"].append({"issue": "Layer has no unambiguous note member or display size"})
                continue
            width, height = size["width"], size["height"]
            try:
                pw, ph = canvas_size(width, height, scale)
            except gn.FormatError as exc:
                row["issues"].append({"issue": str(exc)})
                continue
            paths, stats = render_note_paths(archive, member)
            row.update(stats)
            background = None
            if ink_only:
                row["background_status"] = "ink-only-requested"
            elif binding["attachment_member"] and binding["pdf_page"]:
                try:
                    background = background_png(binding["attachment_member"], binding["pdf_page"], pw, ph)
                    row["background_status"] = "embedded-pdf"
                except (RuntimeError, ValueError, OSError, ZeroDivisionError) as exc:
                    row["background_status"] = "unavailable-white-preview"
                    row["issues"].append({"issue": f"PDF background unavailable: {exc}"})
            elif page.get("attachment_id") is None:
                row["background_status"] = "white-no-attachment"
            else:
                row["background_status"] = "unavailable-white-preview"
                row["issues"].append({"issue": "Attachment is not a resolved embedded PDF"})
            svg = make_svg(width, height, paths, background)
            outputs = {}
            if output_format in ("svg", "both"):
                outputs["svg"] = svg
            if output_format in ("png", "both"):
                try:
                    outputs["png"] = render_png(pymupdf, svg, pw, ph)
                except (RuntimeError, ValueError, OSError) as exc:
                    row["issues"].append({"issue": f"PNG rendering failed: {exc}"})
            for extension, data in outputs.items():
                name = f"layer-{index:03d}.{extension}"
                with (root / name).open("xb") as output:
                    output.write(data)
                row["files"][extension] = name
            if outputs:
                row["status"] = "partial" if row["issues"] or row["typed_text_records_not_rendered"] else "rendered"
    counts = collections.Counter(row["status"] for row in layers)
    report = {"schema_marker": inspection["schema_marker"], "observed_rendering_evidence_schema": 31,
              "complete_format_support": False, "final_visible_state_reconstructed": False,
              "goodnotes_app_visual_comparison_performed": False, "scale": scale, "format": output_format,
              "selected_layers": len(layers), "layers_rendered": counts["rendered"] + counts["partial"],
              "layers_partial": counts["partial"], "layers_skipped": counts["skipped"],
              "decoded_stroke_records": sum(row.get("decoded_stroke_records", 0) for row in layers),
              "rendered_nonempty_paths": sum(row.get("rendered_nonempty_paths", 0) for row in layers),
              "empty_geometry_records": sum(row.get("empty_geometry_records", 0) for row in layers),
              "structure_issues": inspection["structure_issues"], "layers": layers}
    gn.write_json(root / "render.json", report)
    return report
