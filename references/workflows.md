# Reusable workflows

## Inspect and extract

`inspect INPUT.goodnotes --report inspect.json` reports members, schema, event counts, native outline records, PDF attachments/bookmarks, page/layer bindings, and note-file associations. The JSON report distinguishes an embedded PDF page reference from a notebook page ordinal and can inspect zero or multiple embedded PDFs.

`extract INPUT.goodnotes --out-dir extracted` writes all original members under `raw/`, recognized PDFs under `pdf/`, and decoded stroke blobs under `decoded-strokes/`. Use a new directory. Real extracted content stays outside the published skill.

Key fields in the inspection and extraction reports:

| Field | Interpretation |
| --- | --- |
| `embedded_pdfs` | Individual PDF member paths, page counts and bookmark entries when readable. |
| `page_records`, `page_note_bindings` | Observed page IDs, display size (when the float fields are available), layer IDs, logical attachment IDs (on page records), embedded member paths and note-member associations. |
| `pdf_page_reference`, `pdf_page` | Observed event field 5 and its interpreted PDF page when linked to a recognized PDF. Pair PDF page numbers with `attachment_member`. |
| `notebook_page` | One-based order derived only for schema 35 with one layer per page, one document ID and the exact contiguous `4HRndNNN` sort-key sequence. Otherwise null. |
| `native_outline_records` | Latest outline record by file order, with title, item and parent IDs and destination. Visibility and CRDT state remain unresolved. |
| `unbound_notes`, `structure_issues` | Note files without unambiguous associations and structural problems in the indexes, events or PDF metadata. |
| `typed_text_objects`, `decoded_stroke_objects`, `recognition_candidates` | Decoded objects with source record/field indexes, member, and available page/layer identity. Stroke entries link to distinct TPL files relative to the extraction directory. |
| `unknown_note_field_counts`, `extraction_issues` | Unknown note field numbers and recoverable note/frame decoding errors, while original bytes remain under `raw/`. |

The legacy `page_mapping_verified` flag is true only when the complete single-PDF page/layer map can be validated. Missing PDF metadata or pypdf does not prevent native record extraction. In a malformed length-prefixed stream, recovery stops at the first untrustworthy frame boundary. Independent valid frames and objects are processed even when another object cannot be decoded. ZIP-level corruption is still an error.

## Render ink previews

```sh
python -m pip install -r requirements-render.txt
python scripts/goodnotes_toolkit.py inspect notebook.goodnotes --report inspect.json
python scripts/goodnotes_toolkit.py render notebook.goodnotes --out-dir rendered
python scripts/goodnotes_toolkit.py render notebook.goodnotes --sort-key KEY --format png --out-dir sampled
```

`render` reads the archive without modifying it and writes independent previews for note-layer bindings. It uses page event field 8 for display dimensions, decompresses observed TPL outline records, and draws filled vector paths with the RGBA color stored in the stroke. A resolved PDF template is rasterized at the requested scale and embedded under the ink. SVG output is self-contained. PyMuPDF is optional for basic inspection/extraction and is required to render PDF backgrounds or PNG files. Running `--format svg --ink-only` needs only the native record decoder.

Select exact `--layer-id ID` or `--sort-key KEY` values from `inspect.json`. Repeat the same selection option for several layers, or omit it for all available layers. Multiple layers can reuse one PDF template page. Their output files stay separate, and unidentified notebook order is not fabricated. An unresolved note member or display size skips that layer. A missing or unreadable attached PDF is recorded and a white canvas can be used for the experimental ink preview. Use `--ink-only` for an intentional white background. Lower `--scale` if the 32-million-pixel limit is reached.

`render.json` contains:

- `schema_marker`, `observed_rendering_evidence_schema`, `selected_layers`, `layers_rendered`, `layers_partial`, and `layers_skipped`.
- Per-layer identity, display size, `background_status`, output `files`, `decoded_stroke_records`, `rendered_nonempty_paths`, `empty_geometry_records`, `tpl_formats`, `colors`, `note_field_counts`, `typed_text_records_not_rendered`, and `issues`.
- False flags for complete-format support, final visible-state reconstruction, and comparison with the Goodnotes app. A layer with typed text or decoding errors is reported as partial. Uninterpreted note metadata and object types may remain even on a rendered layer. If no layer produces an output, the command writes its report and exits with status 2.

Open the rendered image to read handwriting and interpret spatial annotations. Compare native recognition-cache candidates from `extract` with the visual reading. The renderer does not perform OCR, reconstruct all application history/state, or render typed text, audio, stickers, and all special objects. Include only synthetic data and generic code in public contributions.

## Restore native outlines

```sh
python scripts/goodnotes_toolkit.py add-outlines notebook.goodnotes --reference working.goodnotes --output outlined.goodnotes
```

The reference mode locates the last N native outline events in the reference, where N is the current embedded PDF bookmark count. It verifies that this set has unique IDs and exactly matches the current PDF titles, page numbers, and hierarchy. It then copies the proven record shapes while allocating new item/event IDs and mapping target layers/document IDs to the current notebook. Original source events remain an exact byte prefix.

If the reference differs, stop and inspect; do not adapt titles or destinations silently. The source and reference are both local files. Neither is packaged or published.

If a matching working reference is unavailable, omit `--reference`. The helper uses an existing source outline record and the observed creation-state shape. It verifies structure but reports this as inferred synthesis, requiring an app import test. A source without an outline template needs a compatible reference; the script does not manufacture an unobserved schema from nothing.

The source must have one PDF and one unambiguous layer per PDF page. Duplicate/partial existing matching outlines are detected by title, page, and ancestor-title path. A complete match is a no-op. Partial matches stop; removal, restoration of hidden state, or merging requires targeted analysis. More than four levels stops the mutation because deeper nesting has not been validated by this workflow.

## Replace a PDF and prepend contents

```sh
python scripts/goodnotes_toolkit.py replace-pdf notebook.goodnotes with-contents.pdf --prepend 20 --output replaced.goodnotes
python scripts/goodnotes_toolkit.py add-outlines replaced.goodnotes --reference working.goodnotes --output replaced-outlined.goodnotes
```

`--prepend 0` supports replacing with a same-page-count PDF whose content/layout invariants still match, for example added PDF bookmarks without body changes. Positive values support front-added pages only. Nonuniform insertion, deletion, or reordering is outside this executable helper; it needs an explicit old→new mapping and a new tested implementation.

All original pages must match the new PDF at `old_page + prepend`, including decoded content streams, recursive resource-stream checksums, geometry, and rotation. This prevents accidental annotation drift. A cleaner scan or reflowed edition will fail these checks; do not bypass them and describe alignment as proven.

For supported front insertion, preserve original logical attachment IDs and shift their ranges. Add one new attachment range for at most 100 front pages and reference the same PDF member. Create empty notes and page/layer records for added pages; remap each original layer sort key from `4HRndNNN` to its shifted key. The helper limits total pages to 999 because the validated fixed-width sort-key pattern would need additional investigation beyond that.

The preview is preserved (it may still show the original cover); this has no effect on page links. If the user requests preview refresh, render the new first PDF page and replace only `thumbnail.jpg`, verifying it separately.

## Verify and report

Mutation outputs are written via a temporary sibling and moved into place only after verification. Existing destinations are refused. For outlines, every member except `index.events.pb` must hash identically. For replacement, all original note files and handwriting caches must hash identically; only an explicit allowlist of members is changed. Run CRC, member uniqueness, target, hierarchy, attachment-range, source-hash, and original-event checks. Save the structured report beside the new archive.

Application validation is separate. State which format has a user-confirmed import and which output has only structural verification. If a working shape stops being recognized after an app update, compare an app-generated re-export after adding a named manual outline. Do not overwrite notebooks or publish personal notebook content while investigating.
