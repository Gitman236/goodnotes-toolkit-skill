---
name: goodnotes-toolkit
description: Inspect, extract, and render observed .goodnotes ink paths and PDF backgrounds; read handwriting, compare recognition caches, preserve editable notes during compatible PDF replacement, and restore native outlines. Rendering covers the observed TPL profile. Handwriting transcription and symbol interpretation require visual review.
license: MIT
---

# Goodnotes Toolkit

Use `scripts/goodnotes_toolkit.py` for read-only inspection, extraction, and experimental ink previews. Rendering was exercised on an actual schema-31 export. Outline and background mutations require the observed schema-35 profile. The skill distinguishes decoded structure, verbatim preservation, inferred field semantics, visual preview, and actual Goodnotes import validation.

## Choose the operation

- Inspect: `python scripts/goodnotes_toolkit.py inspect INPUT.goodnotes --report inspect.json`
- Extract PDF, original layer data, typed text, and handwriting candidates: `python scripts/goodnotes_toolkit.py extract INPUT.goodnotes --out-dir extracted`
- Render observed ink paths and their PDF background: `python scripts/goodnotes_toolkit.py render INPUT.goodnotes --out-dir rendered`
- Add native outlines from the embedded PDF: `python scripts/goodnotes_toolkit.py add-outlines INPUT.goodnotes --output outlined.goodnotes --reference KNOWN_WORKING.goodnotes`
- Replace a background with an otherwise identical PDF, optionally with front contents pages: `python scripts/goodnotes_toolkit.py replace-pdf INPUT.goodnotes NEW.pdf --prepend 20 --output replaced.goodnotes`

Run `--help` for options. Use Python 3.10+. Install `requirements.txt` for PDF metadata and mutations, or `requirements-render.txt` for rendering PDF backgrounds and PNGs. Native note extraction can continue if PDF metadata is unavailable. An ink-only SVG can be rendered without PyMuPDF using `--ink-only --format svg`. Paths are arguments, never hardcoded to one computer, title, or page count.

## Invariants that matter

1. Read the input before choosing a mutation. Keep the source immutable; use a new output path. The helper rejects duplicate ZIP members, encrypted entries, unsafe extraction paths, and unsupported mutation profiles.
2. For outline repair, use **the current document's** page/layer/document IDs. Goodnotes export/import can remap all of them. A working reference supplies record shape and hierarchy, not destination IDs.
3. Preserve all original events, annotation files, and unknown objects during outline additions. The helper appends only native outline events and verifies every other member byte-for-byte.
4. PDF replacement supports a single embedded PDF with unambiguous contiguous page/layer mappings. It verifies content streams, resource streams, page dimensions, and rotation, then adjusts PDF page references, attachment ranges, layer order, and attachment search-cache page numbers. Added front pages receive their own empty note records. It does not migrate annotations across changed layout.
5. If replacement introduces PDF bookmarks, run `add-outlines` on the replacement result. Replacing a PDF attachment does not execute Goodnotes' normal PDF-import outline conversion.
6. Reports may contain titles, typed notes, or recognition text. Keep them local unless the user explicitly requests sharing. Do not include user notebooks, textbooks, extracted PDFs, credentials, or real-note fixtures when publishing this skill.

Respect third-party copyright and the user's authority to process the supplied files. If the task concerns publication, redistribution, or a rights complaint, read [NOTICE.md](NOTICE.md). The notice does not grant rights to notebook contents or promise immunity from liability; it does not add a routine permission question to ordinary authorized local processing.

## Outline repair

Read [references/workflows.md](references/workflows.md) for native-outline synthesis and reference-transfer modes. A provided working reference must match the input PDF bookmark titles, destinations, and hierarchy; mismatches stop the helper. Without a reference, the helper can synthesize the same observed record shape from an existing source outline record, but application compatibility is unverified. Never label this mode as proven on an unseen file.

Check the resulting report for title count, page targets, parent references, preserved-member checksums, and source immutability. Existing complete matching native outlines cause a no-op; partial matches stop to avoid duplicates. Hidden/deleted/updated existing entries require a targeted analysis of event state, not blindly resetting unknown booleans.

After delivering a new notebook, state whether it has been imported into Goodnotes. The original outline-transfer format was confirmed working by the user, including four levels; that is evidence for this profile, not all Goodnotes versions. If the app still hides outlines, request a re-export after the user manually adds one named test outline and compare the exported events. Avoid repeated speculative repacks.

## Render and understand handwriting

1. Run `inspect` and read `page_records`, `page_note_bindings`, and `embedded_pdfs`. On exports that reuse the same PDF template, several distinct note layers can point to one background page. The renderer produces each layer independently. Do not invent notebook page numbers from an unverified sort-key scheme.
2. Use the `render` command. For a few pages, repeat `--layer-id ID` or `--sort-key KEY` with exact identifiers from the inspection report. Outputs default to PNG and self-contained SVG in a new directory. Use `--format svg`, `--format png`, or `--ink-only` when useful. Lower `--scale` for large pages.
3. Read `render.json` and check `layers_rendered`, `layers_partial`, `layers_skipped`, per-layer `background_status`, `issues`, and `typed_text_records_not_rendered`. Unsupported TPL records are reported, and empty geometry is counted separately. The output is an experimental ink preview of observed geometry, with application-visible history, other object types, and transforms still requiring validation.
4. For the user's handwriting content, view the PNG or SVG, visually transcribe Arabic/Chinese/other text, and interpret arrows, grouping, circles, and comparisons using their spatial context. Distinguish observed marks from inferred intentions, preserve uncertainty, and use the extraction report's recognition alternatives only as supporting evidence. If available, compare an app export for tasks requiring exact current visual state.

Read [render workflow](references/workflows.md#render-ink-previews) and [observed geometry](references/format.md#observed-tpl-ink-path-rendering) for the exact supported record layout and evidence.

## Handwriting and scope

Read [references/format.md](references/format.md) when interpreting protobuf fields, compression, or note/search objects. Extraction emits original bytes and structured candidates; it does not claim final visible-object reconstruction. Stroke records can include historical operations. Counts of records are not counts of currently visible strokes.

For notebooks without an embedded PDF, or with multiple PDFs, inspect `page_records`, `page_note_bindings`, `embedded_pdfs`, and `native_outline_records` in the report. Prefer page/layer IDs to PDF page references when joining text, strokes, and recognition groups. `notebook_page` is only populated for the observed contiguous sort-key profile. Review `unbound_notes`, `structure_issues`, and `extraction_issues` before relying on the result. Complete frames before malformed records can be recovered, with raw member bytes retained. See [report fields](references/workflows.md#inspect-and-extract).

Handwriting recognition caches include alternative spellings, blank strings, line breaks, symbols, and errors. Do not concatenate the first candidate and present it as an accurate transcript. For actual transcription, use the experimental `render` preview when the observed TPL geometry is supported, or an app export when the exact visible state is required. Visually read the page and check amounts, debit/credit direction, equations, and arrows against the visual evidence. Do not invent an accuracy percentage without a visual ground-truth comparison.

For audio, stickers, unusual images, transforms, or unknown schema versions, inspect and preserve bytes, report the unverified area, and extend only after obtaining evidence. Do not advertise full-format support.
