# Edit Text, Server Half: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add two server routes that let the Edit PDF workspace find editable text lines and then apply text edits and redactions to a PDF, with the old content truly removed and a report of what happened.

**Architecture:** A new module `edit_engine.py` holds all logic (line extraction, font choice, fitting, applying edits then redactions). `convert.py` gains two CLI modes that call it, and `server.js` gains two routes that call those modes, the same way the existing routes do. The existing `/edit-text/*` and `/redact/apply` routes stay untouched; nothing in the front end calls them.

**Tech Stack:** Python 3 with PyMuPDF (`pymupdf` 2.2 here), Node/Express, `unittest` and `node --test`.

**Spec:** `/home/user/PDF_Studio/docs/superpowers/specs/2026-11-30-edit-pdf-workspace-design.md` (sections "Edit Text (second phase)" and "Export order"). The client half is `/home/user/PDF_Studio/docs/superpowers/plans/2026-11-30-edit-text-workspace.md` and depends on the JSON contract in Task 6.

## Amendments to the spec found while planning (need owner approval)

1. **Subset fonts cannot be reused for new text.** I tested PyMuPDF 2.2: a font extracted from a subset (the usual case for Word and Google exports) answers "no" to `has_glyph` for every character, even letters printed on the page, and `insert_text` has no way to take a font buffer. So the font order becomes: (a) the page's own font only when it is embedded **in full** (not subset, name has no `ABCDEF+` prefix) and has every needed letter; (b) otherwise a metric-compatible open font matched by family and weight (Arial and Helvetica to Liberation Sans, Times New Roman to Liberation Serif, Courier New to Liberation Mono, Calibri to Carlito, Cambria to Caladea); (c) otherwise the built-in Helvetica, Times or Courier. In practice most real files will get (b), and the report says "Used Carlito, a close match for Calibri". The spec's promise of "page font whenever it has the letters" is kept only for fully embedded fonts.
2. **Pages with `/Rotate` set are not editable.** PyMuPDF reports text coordinates in the unrotated page space, which does not match what the workspace shows. Lines on those pages come back `editable: false, reason: "rotated-page"`, in line with the spec's non-goal of editing rotated text.

## Global Constraints

- Only left to right, horizontal lines are editable (spec). A line with any right to left character or a `dir` other than `(1, 0)` is `editable: false`.
- One font per edited line, never a mix inside a line (spec).
- Fit rule (spec): run into free space to the right when nothing else is there; otherwise shrink to fit but never below 80% of the original size; below that the edit is not applied, the old text stays, and the report says so. Nothing is clipped silently.
- Placement uses the original baseline origin, accurate to 1 point (spec).
- Order (spec): text edits first (backgrounds sampled before anything is removed), then redactions with true removal. Pages are never flattened to pictures.
- Bold and italic on edited text always use the substitute font's matching variant, and the report says so (spec).
- Reuse the existing request limits, `checkApiKey`, `rateLimit`, heartbeat streaming and JSON-with-`ok` reply shape of the existing routes.
- Licence: this repo is AGPL-3.0 now. Keep the README licence section accurate if a dependency is added.
- No em dashes in README or user-facing copy.

## Review Focus

1. A subset-font line edited with letters that are not on the page (for example "ö" or "€"): the line must still render every letter, in a substitute font, and be reported; never blank squares.
2. Two tightly spaced lines, edit the top one: the removal box must not eat letters of the line below or above.
3. A redaction that overlaps an edited line, and an image under a redaction box: the redacted text and pixels must be gone from extraction, other text on the same page must stay selectable.
4. A line whose new text is far wider than the space available (long replacement near the right margin or next to another text block): shrinks to 80% at most, otherwise left unchanged and reported, never overlapping its neighbour.
5. A page with `/Rotate 90`, a right to left line, and an empty or whitespace replacement: refused or handled with a clear report, never a crash or a silently wrong edit.

## File Structure

- Create `edit_engine.py`: all editing logic; no I/O beyond file paths passed in.
- Modify `convert.py`: two CLI modes `edit-lines` and `edit-apply`, usage docstring.
- Modify `server.js`: routes `POST /edit-pdf/lines` and `POST /edit-pdf/apply`.
- Modify `Dockerfile`: install `fonts-crosextra-carlito` and `fonts-crosextra-caladea`.
- Create `tests/test_edit_engine.py` (engine) and `tests/edit-routes.test.js` (routes). Update `package.json` `test` script.
- Modify `README.md`: endpoints table and a short Edit PDF section.

## Task 1: Fonts and the substitute table

**Files:** Modify `Dockerfile`; create `edit_engine.py`, `tests/test_edit_engine.py`.

**Interfaces:**
- Produces: `substitute_for(font_name: str, bold: bool, italic: bool) -> Substitute | None` where `Substitute` is a `NamedTuple(path: str, display: str)`; `builtin_code(font_name: str, bold: bool, italic: bool) -> str` (PyMuPDF base-14 code such as `helv`, `tibo`); `ink_hex(color_int: int) -> str` (`"#rrggbb"`).

- [ ] **Step 1: Write failing tests** in `tests/test_edit_engine.py`, class `SubstituteTests`: `test_arial_maps_to_liberation_sans_regular_and_bold`, `test_times_new_roman_maps_to_liberation_serif`, `test_calibri_maps_to_carlito_and_cambria_to_caladea`, `test_italic_and_bold_pick_the_matching_variant_file` (assert the returned `path` file name ends `-BoldItalic.ttf` for bold plus italic and that the file exists), `test_unknown_family_returns_none`, `test_subset_prefix_is_ignored` (`"ABCDEF+Calibri-Bold"` matches Calibri bold), `test_builtin_code_helvetica_bold_italic_is_hebi`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_edit_engine -v`. Expect FAIL (module missing).
- [ ] **Step 3: Implement** the three functions in `edit_engine.py`. Match on a lowercase, prefix-stripped family name (split on `+`, drop style words). Font files live in `/usr/share/fonts/truetype/{liberation,crosextra}/`; Liberation names are `LiberationSans-Regular.ttf` style, Carlito is `Carlito-Regular.ttf`, Caladea is `Caladea-Regular.ttf`.
- [ ] **Step 4:** Add `fonts-crosextra-carlito fonts-crosextra-caladea` to the `apt-get install` list in `Dockerfile` (they are already present in this sandbox, so no local run is needed for it). Also add `COPY edit_engine.py .` after `COPY convert.py .` (the Dockerfile copies files by name; a missing line means the deploy starts without the module).
- [ ] **Step 5:** Run the tests again. Expect PASS. Commit `feat: font substitute table for Edit Text`.

## Task 2: Find editable lines

**Files:** Modify `edit_engine.py`, `tests/test_edit_engine.py`.

**Interfaces:**
- Consumes: `ink_hex`.
- Produces: `extract_lines(pdf_path: str) -> dict` returning `{"pages": [{"pageIndex": int, "width": float, "height": float, "rotation": int, "lines": [Line]}]}` where `Line = {"id": "p{page}l{n}", "bbox": [x0,y0,x1,y1], "origin": [x,y], "text": str, "font": str, "size": float, "color": "#rrggbb", "bold": bool, "italic": bool, "embedded": bool, "subset": bool, "editable": bool, "reason": str | None}`. `reason` is one of `"rotated-page"`, `"vertical-text"`, `"right-to-left"`, `"empty"`, or `None`.

- [ ] **Step 1: Write failing tests**, class `ExtractLinesTests`, using a `make_pdf` helper like the one in `tests/test_pptx.py`: `test_returns_one_line_with_font_size_color_and_origin` (Helvetica 11pt red line at (72, 100): `origin == [72.0, 100.0]`, `size == 11`, `color == "#ff0000"`), `test_bold_and_italic_flags_come_from_the_font`, `test_subset_embedded_font_is_marked_subset_and_embedded` (build with `insert_text(..., fontfile=Carlito)` then `doc.subset_fonts()`), `test_full_embedded_font_is_not_subset`, `test_unembedded_base14_is_not_embedded`, `test_rotated_page_lines_are_not_editable` (`set_rotation(90)`, reason `"rotated-page"`), `test_vertical_line_is_not_editable` (text drawn with `morph`/rotate 90, reason `"vertical-text"`), `test_arabic_line_is_not_editable` (reason `"right-to-left"`, use `unicodedata.bidirectional` classes `R`, `AL`), `test_line_ids_are_unique_and_stable_between_calls`.
- [ ] **Step 2:** Run. Expect FAIL.
- [ ] **Step 3: Implement** `extract_lines` from `page.get_text("dict")`: one `Line` per PyMuPDF line; take font, size, color, flags and `origin` from the first non-blank span; `text` is the span texts joined; `embedded`/`subset` from `page.get_fonts(full=True)` matched by font name (subset means the raw name matches `^[A-Z]{6}\+`); bold is flag bit 16 or "bold" in name, italic is bit 2 or "italic"/"oblique" in name.
- [ ] **Step 4:** Run. Expect PASS. Commit `feat: find editable text lines`.

## Task 3: Choose the font for one edited line

**Files:** Modify `edit_engine.py`, `tests/test_edit_engine.py`.

**Interfaces:**
- Consumes: `Line`, `substitute_for`, `builtin_code`.
- Produces: `FontChoice = NamedTuple(source: str, name: str, fontfile: str | None, builtin: str | None, missing: list[str], note: str)` with `source in {"page", "substitute", "builtin"}`; `choose_font(doc: pymupdf.Document, page_no: int, line: dict, new_text: str, bold: bool, italic: bool) -> FontChoice`.

- [ ] **Step 1: Write failing tests**, class `ChooseFontTests`: `test_full_embedded_font_with_all_letters_is_reused` (source `"page"`, `fontfile` is a temp file holding the extracted font), `test_full_embedded_font_missing_a_letter_falls_back_to_substitute_and_lists_it` (new text contains a letter the font lacks; `missing == ["€"]`), `test_subset_font_is_replaced_by_its_metric_match` (Carlito subset gives `source == "substitute"`, `name` contains `"Carlito"`), `test_arial_named_font_uses_liberation_sans`, `test_unembedded_helvetica_uses_builtin_code` (`builtin == "helv"`), `test_bold_request_on_page_font_uses_substitute_bold_variant` (source `"substitute"`, note mentions bold), `test_letter_no_font_has_returns_builtin_and_lists_it` (e.g. a CJK letter with every candidate lacking it: `missing` has it, source `"builtin"`).
- [ ] **Step 2:** Run. Expect FAIL.
- [ ] **Step 3: Implement** in the order from Amendment 1. Check coverage with `pymupdf.Font(fontfile=path).has_glyph(ord(ch))` for each character of `new_text` ignoring whitespace; extract the page font with `doc.extract_font(xref)` and write it to a temp file only when it is full and the check passes. Set `note` to a short sentence the client can show, for example "Used Carlito, a close match for Calibri".
- [ ] **Step 4:** Run. Expect PASS. Commit `feat: choose a font for edited text`.

## Task 4: Fit the new text

**Files:** Modify `edit_engine.py`, `tests/test_edit_engine.py`.

**Interfaces:**
- Consumes: `FontChoice`.
- Produces: `Fit = NamedTuple(status: str, size: float, scale: float, reason: str | None)` with `status in {"fits", "shrunk", "skipped"}` and `reason == "too-wide"` when skipped; `fit_new_text(page: pymupdf.Page, bbox: list[float], origin: list[float], new_text: str, font: FontChoice, size: float) -> Fit`.

- [ ] **Step 1: Write failing tests**, class `FitTests` (page 612 wide, a line at x 72 with size 12): `test_shorter_text_fits_at_full_size`, `test_longer_text_runs_into_free_space_to_the_right` (nothing to the right, text 130% of old width: `status "fits"`, `scale == 1.0`), `test_text_stops_at_the_next_text_block` (another word 200pt to the right limits the room; text needing 110% of the room gives `status "shrunk"`, `0.8 <= scale < 1`), `test_text_needing_far_more_room_is_skipped` (needs 130% of room: `status "skipped"`, reason `"too-wide"`), `test_page_margin_of_18pt_is_respected`.
- [ ] **Step 2:** Run. Expect FAIL.
- [ ] **Step 3: Implement.** Room to the right = (smallest `x0` of any other word or image rectangle that overlaps the line's vertical span and starts right of `bbox[2]`, minus 2 pt) or (`page.rect.x1 - 18`), whichever is smaller, minus `origin[0]`. Width comes from `pymupdf.Font(...).text_length(new_text, size)` (use the choice's file or builtin code). If it fits, `fits`. Otherwise `scale = room / width`; `scale >= 0.8` gives `shrunk` with size rounded down to 0.1 pt, else `skipped`.
- [ ] **Step 4:** Run. Expect PASS. Commit `feat: fit edited text without clipping`.

## Task 5: Apply edits, then redactions

**Files:** Modify `edit_engine.py`, `tests/test_edit_engine.py`.

**Interfaces:**
- Consumes: `choose_font`, `fit_new_text`, existing helpers in `convert.py` are NOT imported (avoid a circular import); copy `_sample_background_color` into `edit_engine.py` (same body) and leave the original alone.
- Produces: `apply_edit_job(input_pdf: str, output_pdf: str, edits: list[dict], redactions: list[dict]) -> list[dict]` returning the report. Edit input: `{"id", "page", "bbox", "origin", "newText", "size", "color", "bold", "italic", "font"}`. Redaction input: `{"id", "page", "bbox", "color"}`. Report entry: `{"id", "status": "applied" | "skipped", "removed": bool, "fontSource": "page" | "substitute" | "builtin" | None, "fontName": str | None, "missing": list[str], "scale": float, "reason": "too-wide" | "unsupported" | None, "note": str}`. Redactions get no report entry unless they cannot be applied.

- [ ] **Step 1: Write failing tests**, class `ApplyJobTests`: `test_old_text_is_gone_and_new_text_is_present` (extract with `page.get_text()` after), `test_new_text_baseline_is_within_one_point_of_original` (compare span origin), `test_neighbour_lines_are_untouched` (two lines 14pt apart, edit one, other text identical), `test_skipped_edit_leaves_old_text_and_reports_too_wide`, `test_empty_new_text_removes_the_line` (`removed` true, `status "applied"`), `test_edit_on_a_different_page_does_not_touch_others`, `test_redaction_removes_text_and_keeps_other_text_selectable` (page still has text elsewhere after: no flatten, `len(page.get_images()) == 0`), `test_redaction_blanks_pixels_of_an_image_under_the_box` (image under box has changed pixels, image still present elsewhere), `test_redaction_over_an_edited_line_removes_the_new_text_too`, `test_vector_graphics_under_an_edit_box_survive` (a drawn rectangle behind the edited line remains), `test_backgrounds_are_sampled_before_removal` (coloured background: replacement text sits on the same colour), `test_edit_with_unsupported_line_is_skipped_with_reason_unsupported`.
- [ ] **Step 2:** Run. Expect FAIL.
- [ ] **Step 3: Implement.** Per page: sample every edit's background first; `add_redact_annot` for each edit box (inset by 0.5 pt top and bottom so neighbours survive) and call `apply_redactions(images=PDF_REDACT_IMAGE_NONE, graphics=PDF_REDACT_LINE_ART_NONE)`; draw new text with `page.insert_text(origin, text, fontsize=..., fontname=..., fontfile=..., color=...)` using the fitted size; then, after all edits on every page, apply user redactions with `images=PDF_REDACT_IMAGE_PIXELS, graphics=PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED`. Skipped edits must not be redacted. Save with `garbage=3` and `deflate=True`.
- [ ] **Step 4:** Run. Expect PASS. Commit `feat: apply text edits and redactions with a report`.

## Task 6: CLI modes and routes

**Files:** Modify `convert.py` (docstring and dispatch), `server.js`, `package.json`; create `tests/edit-routes.test.js`.

**Interfaces:**
- Consumes: `extract_lines`, `apply_edit_job`.
- Produces (the contract the client plan relies on):
  - `POST /edit-pdf/lines`: multipart `file`. Reply `{"ok": true, "result": {"pages": [...]}}` (shape from Task 2), or `{"ok": false, "error": str}`.
  - `POST /edit-pdf/apply`: multipart `file`, form fields `edits` and `redactions` (JSON strings, may be `[]`). Reply `{"ok": true, "data": base64, "filename": "edited.pdf", "mime": "application/pdf", "report": [...]}` (shape from Task 5), or `{"ok": false, "error": str}`.
  - CLI: `python3 convert.py edit-lines in.pdf out.json` and `python3 convert.py edit-apply in.pdf out.pdf job.json` where `job.json` is `{"edits": [...], "redactions": [...]}` and the report is written to `out.pdf.report.json` beside the output.

- [ ] **Step 1: Write failing tests** in `tests/edit-routes.test.js` using `node:test`: start `server.js` as a child process on port 38417 with `PORT=38417`, generate a PDF by calling a tiny Python one-liner (`pymupdf`) into a temp file, then assert: `lines_returns_the_line`, `apply_returns_edited_pdf_and_report` (decode `data`, check the report has `status: "applied"`), `apply_rejects_invalid_edits_json_with_400`, `non_pdf_upload_is_rejected_with_400`, `unknown_page_index_reports_skipped_not_500`. Add this file to the `test` script in `package.json`, and add `python3 -m unittest discover -s tests` is already there.
- [ ] **Step 2:** Run `node --test tests/edit-routes.test.js`. Expect FAIL (404).
- [ ] **Step 3: Implement** the CLI modes in `convert.py` and the two routes in `server.js`, copying the structure of `/edit-text/extract` and `/edit-text/apply` (heartbeat, temp directory, `cleanup`, 60 s and 120 s timeouts). Keep the route code in one small helper `runEditJob` used by both new routes only; do not refactor the old ones. Report file is read after the process exits and spliced into the reply.
- [ ] **Step 4:** Run `npm test`. Expect all PASS. Commit `feat: Edit PDF routes`.

## Task 7: Docs and a real file check

**Files:** Modify `README.md`.

- [ ] **Step 1:** Add the two routes to the Endpoints section and a short "Edit PDF" section (font order, fit rule, rotated pages not editable, what the report contains). Re-read the Licence section; no change needed unless a dependency was added.
- [ ] **Step 2:** Run `npm test` once more. Expect PASS.
- [ ] **Step 3:** Build `docker build -t pdfstudio-server-check .` only if Docker is available here; otherwise state in the hand-off that the Dockerfile change (two font packages and one `COPY`) is verified only on Render's first deploy.
- [ ] **Step 4:** Commit `docs: Edit PDF routes`. Do not merge to `main` until the owner approves, because `main` deploys.
