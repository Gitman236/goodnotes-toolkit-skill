"""Synthetic archives only: no real notebooks, textbooks, titles, or ink fixtures."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
import io
import struct
import zipfile

from pypdf import PdfWriter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import goodnotes_toolkit as gn


def event(k, target, payload):
    return gn.encode([(1, 2, target), (k, 2, payload)])


def synthetic_pdf(pages=2, prepend=0, outlines=True):
    writer = PdfWriter()
    for _ in range(prepend):
        writer.add_blank_page(width=300, height=400)
    for _ in range(pages):
        writer.add_blank_page(width=600, height=800)
    if outlines:
        root = writer.add_outline_item("Section A", prepend)
        writer.add_outline_item("Detail A", prepend + min(1, pages - 1), parent=root)
    data = io.BytesIO()
    writer.write(data)
    return data.getvalue()


def make_archive(path, pdf_data=None):
    pdf_data = synthetic_pdf() if pdf_data is None else pdf_data
    doc, aid, blob = gn.uid(), gn.uid(), gn.uid()
    es = [event(30, doc, gn.encode([(1, 2, doc)]))]
    attachment = gn.encode([(1, 2, aid), (2, 2, blob), (5, 0, len(pdf_data)), (6, 2, doc),
                            (10, 1, struct.pack("<d", 1)), (11, 2, gn.uid()),
                            (12, 2, gn.encode([(1, 0, 1), (2, 0, 2)]))])
    es.append(event(6, aid, attachment))
    layers, notes = [], {}
    for page in range(1, 3):
        pid, lid = gn.uid(), gn.uid()
        nid = gn.note_id(lid)
        layers.append(lid)
        p = gn.encode([(1, 2, doc), (2, 2, pid), (4, 2, aid), (5, 0, page),
                       (8, 2, gn.encode([(1, 5, struct.pack("<f", 600)), (2, 5, struct.pack("<f", 800))])),
                       (11, 2, gn.uid())])
        l = gn.encode([(1, 2, doc), (2, 2, lid), (3, 2, gn.register(pid)),
                       (4, 2, gn.register(f"4HRnd{page:03d}".encode())), (11, 2, gn.uid())])
        n = gn.encode([(2, 2, nid), (11, 2, gn.uid()), (15, 2, gn.uid())])
        es += [event(2, pid, p), event(54, lid, l), event(104, nid, n)]
        # An unknown operation and a synthetic typed-text object must survive.
        typed_raw = gn.encode([(1, 2, gn.encode([(1, 2, b"Synthetic typed text")]))])
        compressed = b"bv4-" + struct.pack("<I", len(typed_raw)) + typed_raw + b"bv4$"
        typed_object = gn.encode([(32, 2, gn.encode([(1, 2, gn.encode([(2, 2, compressed)]))]))])
        notes["notes/" + nid.decode()] = gn.framed([gn.encode([(106, 2, b"uninterpreted")]), gn.encode([(21, 2, typed_object)])])
    oid = gn.uid()
    native = gn.encode([(1, 2, layers[0]), (2, 2, oid), (3, 2, gn.register()), (4, 2, gn.register()),
                        (5, 2, gn.register(b"Legacy Example")), (6, 2, gn.register()),
                        (10, 1, struct.pack("<d", 100)), (11, 2, gn.uid()), (13, 0, 1234),
                        (14, 0, 1000), (15, 2, gn.register(b"")), (16, 0, 26), (17, 2, doc)])
    es += [event(65, layers[0], native), event(106, doc, gn.encode([(900, 2, b"future-event")]))]
    blob_path = "attachments/" + blob.decode()
    members = {
        "schema.pb": gn.encode([(1, 0, 35)]), "document.info.pb": b"",
        "index.events.pb": gn.framed(es),
        "index.attachments.pb": gn.framed([gn.encode([(1, 2, aid), (2, 2, blob_path.encode())])]),
        "index.notes.pb": gn.framed([gn.encode([(1, 2, name[6:].encode()), (2, 2, name.encode())]) for name in notes]),
        "index.search.pb": b"", blob_path: pdf_data,
        "search/" + aid.decode(): gn.framed([gn.encode([(2, 0, p), (3, 2, b"")]) for p in (1, 2)]),
        "thumbnail.jpg": b"opaque-preview-preserved", **notes,
    }
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as out:
        for name, data in members.items():
            out.writestr(name, data)


def archive_members(path):
    with gn.open_archive(path) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def write_archive(path, members):
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def apple_raw(data):
    return b"bv4-" + struct.pack("<I", len(data)) + data + b"bv4$"


class WireTests(unittest.TestCase):
    def test_unknown_and_noncanonical_field_bytes_preserved(self):
        data = b"\x08\x81\x00" + gn.encode([(888, 2, b"unknown"), (2, 0, 5)])
        new = gn.put(data, 2, 7)
        self.assertEqual(new[:3], data[:3])
        self.assertEqual(gn.get(new, 888), b"unknown")
        self.assertEqual(gn.get(new, 2), 7)

    def test_truncated_records_and_frames_rejected(self):
        for data in (b"\x12\x05ab", b"\x0d\0", b"\x80"):
            with self.assertRaises(gn.FormatError): gn.fields(data)
        with self.assertRaises(gn.FormatError): gn.frames(b"\x05a")

    def test_lz4_cross_block_history_and_trailer(self):
        data = b"bv4-" + struct.pack("<I", 4) + b"abcd"
        # A four-byte match using the preceding raw block as dictionary, then a literal.
        compressed = b"\x00\x04\x00\x10X"
        data += b"bv41" + struct.pack("<II", 5, len(compressed)) + compressed + b"bv4$TAIL"
        self.assertEqual(gn.unpack_apple(data), (b"abcdabcdX", 4))
        with self.assertRaises(gn.FormatError): gn.unpack_apple(data, limit=8)
        with self.assertRaises(gn.FormatError): gn.lz4_block(b"\x00\x00\x00")

    def test_lz4_long_overlapping_match_and_nonoverlapping_match(self):
        self.assertEqual(gn.lz4_block(b"\x36abc\x03\x00"), b"abcabcabcabca")
        self.assertEqual(gn.lz4_block(b"\x60abcdef\x06\x00"), b"abcdefabcd")
        count = 1_000_000
        extensions, tail = divmod(count - 19, 255)
        compressed = b"\x1fX\x01\x00" + b"\xff" * extensions + bytes([tail])
        self.assertEqual(gn.lz4_block(compressed), b"X" * (count + 1))
        with self.assertRaises(gn.FormatError):
            gn.lz4_block(compressed, limit=count)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "source.goodnotes"
        make_archive(self.source)

    def tearDown(self):
        self.tmp.cleanup()

    def test_outline_synthesis_preservation_and_idempotence(self):
        with gn.open_archive(self.source) as z:
            old = z.read("index.events.pb")
            patch, report = gn.add_outline_data(z)
        self.assertEqual(report["native_entries_added"], 2)
        self.assertTrue(patch.startswith(old))
        output = self.root / "outlined.goodnotes"
        gn.repack_verified(self.source, output, {"index.events.pb": patch})
        with gn.open_archive(output) as z:
            again, report = gn.add_outline_data(z)
        self.assertIsNone(again)
        self.assertEqual(report["status"], "already-present")

    def test_reference_transfer_remaps_current_document_and_layers(self):
        with gn.open_archive(self.source) as z:
            patch, _ = gn.add_outline_data(z)
        reference = self.root / "working.goodnotes"
        gn.repack_verified(self.source, reference, {"index.events.pb": patch})
        second = self.root / "new-ids.goodnotes"
        make_archive(second)
        with gn.open_archive(second) as z, gn.open_archive(reference) as ref:
            transferred, report = gn.add_outline_data(z, ref)
            current_doc = gn.get(gn.body(gn.events_of(z)[0]), 1)
            _, _, l2p, _ = gn.mapping(gn.events_of(z))
        self.assertEqual(report["mode"], "reference-shape-transfer")
        for b in gn.frames(transferred)[-2:]:
            self.assertEqual(gn.get(gn.body(b), 17), current_doc)
            self.assertIn(gn.get(gn.body(b), 1), l2p)

    def test_prepend_updates_mapping_preserves_notes_unknown_events(self):
        with gn.open_archive(self.source) as z:
            original_unknown = [b for b in gn.events_of(z) if gn.kind(b) == 106]
            patches, added, report = gn.replace_pdf_data(z, synthetic_pdf(prepend=1), 1)
        output = self.root / "replaced.goodnotes"
        audit = gn.repack_verified(self.source, output, patches, added)
        self.assertTrue(audit["source_immutable"])
        with gn.open_archive(output) as z:
            events = gn.events_of(z)
            _, _, _, p2l = gn.mapping(events, 3)
            self.assertEqual(sorted(p2l), [1, 2, 3])
            self.assertEqual([b for b in events if gn.kind(b) == 106], original_unknown)
            self.assertEqual(gn.inspect(z)["note_files"], 3)

    def test_layout_changes_and_wrong_schema_refused(self):
        writer = PdfWriter()
        for _ in range(2): writer.add_blank_page(width=500, height=800)
        data = io.BytesIO(); writer.write(data)
        with gn.open_archive(self.source) as z:
            with self.assertRaises(gn.FormatError): gn.replace_pdf_data(z, data.getvalue(), 0)
        wrong = self.root / "wrong.goodnotes"
        gn.repack_verified(self.source, wrong, {"schema.pb": gn.encode([(1, 0, 99)])})
        with gn.open_archive(wrong) as z:
            with self.assertRaises(gn.FormatError): gn.add_outline_data(z)

    def test_extract_typed_text_and_opaque_member(self):
        with gn.open_archive(self.source) as z:
            report = gn.extract(z, self.root / "extracted")
        self.assertEqual(len(report["typed_text_objects"]), 2)
        self.assertEqual(report["typed_text_objects"][0]["text"], "Synthetic typed text")
        self.assertEqual((self.root / "extracted/raw/thumbnail.jpg").read_bytes(), b"opaque-preview-preserved")
        self.assertTrue(report["page_mapping_verified"])
        self.assertEqual(report["typed_text_objects"][0]["notebook_page"], 1)
        self.assertEqual(report["native_outline_records"][0]["title"], "Legacy Example")

    def test_notebook_without_pdf_keeps_page_and_note_identity(self):
        members = archive_members(self.source)
        events, layers = [], []
        for record in gn.frames(members["index.events.pb"]):
            kind = gn.kind(record)
            payload = gn.body(record)
            if kind == 6:
                continue
            if kind == 2:
                payload = gn.encode([(f, w, v) for f, w, v in gn.fields(payload) if f not in (4, 5)])
                record = gn.put(record, 2, payload)
            if kind == 54:
                layers.append(gn.get(payload, 2))
            events.append(record)
        members["index.events.pb"] = gn.framed(events)
        members["index.attachments.pb"] = b""
        members = {name: data for name, data in members.items() if not name.startswith("attachments/")}
        cache_name = "search/" + gn.uid().decode()
        alternatives = ["قَلَم", "قلم", ""]
        groups = gn.encode([(3, 2, alternatives[0].encode()), (3, 2, b"\xff")]
                           + [(3, 2, text.encode()) for text in alternatives[1:]])
        members[cache_name] = gn.encode([(5, 2, layers[0]), (6, 2, groups)])
        source = write_archive(self.root / "plain.goodnotes", members)
        with gn.open_archive(source) as archive:
            report = gn.extract(archive, self.root / "plain")
        self.assertFalse(report["page_mapping_verified"])
        self.assertEqual(report["embedded_pdfs"], [])
        self.assertEqual(len(report["page_records"]), 2)
        self.assertEqual(report["unbound_notes"], [])
        typed = report["typed_text_objects"][0]
        recognized = report["recognition_candidates"][0]
        self.assertIsNone(typed["pdf_page"])
        self.assertEqual(typed["notebook_page"], 1)
        self.assertEqual(typed["page_id"], recognized["page_id"])
        self.assertEqual(recognized["candidates"], alternatives)
        self.assertEqual(report["extraction_issues"][0]["candidate_index"], 1)

    def test_multiple_pdfs_are_distinguished_even_with_same_pdf_page(self):
        members = archive_members(self.source)
        aid = gn.uid()
        member = "attachments/" + gn.uid().decode()
        members[member] = synthetic_pdf(pages=1)
        members["index.attachments.pb"] += gn.framed([gn.encode([(1, 2, aid), (2, 2, member.encode())])])
        updated = []
        for record in gn.frames(members["index.events.pb"]):
            if gn.kind(record) == 2 and gn.get(gn.body(record), 5) == 2:
                record = gn.put(record, 2, gn.put(gn.put(gn.body(record), 4, aid), 5, 1))
            updated.append(record)
            if gn.kind(record) == 6:
                attachment = gn.body(record)
                attachment = gn.put(gn.put(attachment, 1, aid), 2, member.split("/")[-1].encode())
                attachment = gn.put(gn.put(attachment, 5, len(members[member])), 11, gn.uid())
                attachment = gn.putpath(attachment, [12, 2], 1)
                updated.append(event(6, aid, attachment))
        members["index.events.pb"] = gn.framed(updated)
        source = write_archive(self.root / "multi.goodnotes", members)
        with gn.open_archive(source) as archive:
            report = gn.extract(archive, self.root / "multi")
            with self.assertRaises(gn.FormatError):
                gn.add_outline_data(archive)
        self.assertEqual(len(report["embedded_pdfs"]), 2)
        self.assertEqual([row["pdf_page"] for row in report["page_note_bindings"]], [1, 1])
        self.assertEqual([row["notebook_page"] for row in report["page_note_bindings"]], [1, 2])
        self.assertEqual(len({obj["attachment_member"] for obj in report["typed_text_objects"]}), 2)
        self.assertEqual(len(list((self.root / "multi/pdf").glob("*.pdf"))), 2)

    def test_unreadable_pdf_does_not_prevent_raw_and_note_extraction(self):
        members = archive_members(self.source)
        member = next(name for name in members if name.startswith("attachments/"))
        members[member] = b"%PDF-damaged"
        source = write_archive(self.root / "damaged-pdf.goodnotes", members)
        with gn.open_archive(source) as archive:
            report = gn.extract(archive, self.root / "damaged-pdf")
        self.assertIsNone(report["pdf_pages"])
        self.assertFalse(report["page_mapping_verified"])
        self.assertEqual(len(report["typed_text_objects"]), 2)
        self.assertTrue(any(issue["member"] == member for issue in report["structure_issues"]))
        self.assertEqual((self.root / "damaged-pdf/raw" / member).read_bytes(), b"%PDF-damaged")

    def test_missing_pdf_dependency_does_not_prevent_native_extraction(self):
        with patch.dict(sys.modules, {"pypdf.errors": None}), gn.open_archive(self.source) as archive:
            report = gn.extract(archive, self.root / "no-pypdf")
        self.assertIsNone(report["pdf_pages"])
        self.assertFalse(report["page_mapping_verified"])
        self.assertEqual(len(report["typed_text_objects"]), 2)
        self.assertEqual(report["typed_text_objects"][0]["notebook_page"], 1)

    def test_damaged_frames_and_objects_do_not_hide_other_records(self):
        members = archive_members(self.source)
        member = next(name for name in members if name.startswith("notes/"))
        stroke_a = b"tpl\0synthetic-one"
        stroke_b = b"tpl\0synthetic-two"
        damaged_object = gn.encode([(7, 2, gn.encode([(2, 2, b"invalid frame")]))])
        valid_objects = gn.encode([(7, 2, gn.encode([(2, 2, apple_raw(stroke))])) for stroke in (stroke_a, stroke_b)])
        # A damaged object in the same message and malformed frame between valid frames.
        members[member] = gn.framed([damaged_object + valid_objects, b"\x00"]) + members[member] + b"\x80"
        members["index.events.pb"] += gn.framed([b"\x00"]) + b"\x80"
        members["schema.pb"] += gn.encode([(900, 2, b"\xff")])
        source = write_archive(self.root / "damaged.goodnotes", members)
        with gn.open_archive(source) as archive:
            report = gn.extract(archive, self.root / "damaged")
        self.assertFalse(report["page_mapping_verified"])
        self.assertEqual(report["decoded_stroke_records"], 2)
        self.assertEqual(len(report["extraction_issues"]), 3)
        self.assertEqual(len(report["structure_issues"]), 2)
        self.assertEqual(len(report["typed_text_objects"]), 2)
        self.assertEqual(report["schema_fields"][-1][2], {"hex": "ff"})
        for obj, payload in zip(report["decoded_stroke_objects"], (stroke_a, stroke_b)):
            self.assertEqual((self.root / "damaged" / obj["path"]).read_bytes(), payload)
        self.assertEqual((self.root / "damaged/raw" / member).read_bytes(), members[member])
        self.assertEqual(json.loads((self.root / "damaged/extraction.json").read_text(encoding="utf-8"))["decoded_stroke_records"], 2)

    def test_unresolved_note_bindings_are_reported_without_guessing(self):
        members = archive_members(self.source)
        records = gn.frames(members["index.notes.pb"])
        first = gn.get(records[0], 1)
        other_path = gn.get(records[1], 2)
        members["index.notes.pb"] += gn.framed([gn.encode([(1, 2, first), (2, 2, other_path)])])
        source = write_archive(self.root / "ambiguous.goodnotes", members)
        with gn.open_archive(source) as archive:
            report = gn.extract(archive, self.root / "ambiguous")
        self.assertEqual(len(report["unbound_notes"]), 1)
        self.assertIsNone(report["typed_text_objects"][0]["page_id"])
        self.assertEqual(len(report["structure_issues"]), 1)

    def test_output_collision_and_unsafe_member_refused(self):
        before = gn.digest_file(self.source)
        with self.assertRaises(gn.FormatError): gn.repack_verified(self.source, self.source, {})
        self.assertEqual(gn.digest_file(self.source), before)
        evil = self.root / "evil.goodnotes"
        with zipfile.ZipFile(evil, "w") as z: z.writestr("../outside", b"no")
        with self.assertRaises(gn.FormatError): gn.open_archive(evil)

    def test_portable_extraction_rejects_path_aliases_and_file_directory_conflicts(self):
        for index, names in enumerate((("notes/x", "notes/X"), ("notes/x", "notes/x/y"),
                                       ("notes/./x",), ("notes/x.",), ("notes/CON.txt",))):
            with self.subTest(names=names):
                path = write_archive(self.root / f"unsafe-{index}.goodnotes", {name: b"" for name in names})
                with self.assertRaises(gn.FormatError):
                    gn.open_archive(path)


if __name__ == "__main__":
    unittest.main()
