# PDF to PowerPoint Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the "coming soon" stub with a working PDF to PowerPoint conversion: editable text boxes over a text-free picture of each page.

**Architecture:** `convert.py` gets a `pptx` mode built from small, testable helpers. Each page is handled on its own one-page copy: horizontal text lines become text boxes, the same lines are removed from a rendered picture of the page, and the picture is placed behind them. `server.js` reuses the existing streaming `convertWithKeepAlive` helper.

**Tech Stack:** Python 3 with PyMuPDF (import as `pymupdf`) and python-pptx, Node/Express, `unittest`.

**Spec:** `docs/superpowers/specs/2026-11-30-pdf-to-pptx-design.md`

## Global Constraints

- Server only: `convert.py`, `server.js`, `Dockerfile`, `README.md`, `tests/`. No change to the front end.
- Add `python-pptx` and `pikepdf` to the Dockerfile `pip3 install` line. No LibreOffice.
- Import `pymupdf`, never `fitz` (deprecated). `convert.py` keeps only `sys` and `os` imports at the top so it still loads without the heavy libraries.
- 1 PDF point = 1 slide point = 12700 EMU. Background picture is rendered at 2x (144 DPI).
- One text box per line of text, no wrapping, zero margins. Font name without its subset prefix; bold, italic, size and colour from the PDF.
- Errors go to stderr as `Error: ...` with exit code 1, like the existing modes. Success prints `OK: <path>`.
- Existing limits stay: 100 MB upload, 180 second server timeout.
- Copy is professional and warm. No em dashes in user-facing messages or docs.
- Run tests with `cd /home/user/pdf-studio-server && python3 -m unittest discover -s tests -v`. Work on branch `claude/loving-brown-qhu48k` and commit after every task.

## Review Focus

- Text containing characters XML cannot hold (NUL, other control characters) must not crash python-pptx (Tasks 1 and 2).
- Text sitting on top of a photo: removing the text must not whiten or erase the photo underneath (Task 2).
- Mixed page sizes: the first page sets the slide size, others are scaled to fit and centered (Task 3).
- Huge scans: backgrounds over 800 KB are saved as JPEG so a long scanned PDF stays within memory (Task 3).
- Locked, corrupt, empty or blank-page PDFs give a clear message or a blank slide, never a traceback or repair prompt (Task 3).

---

### Task 1: Pure helpers

**Files:**
- Modify: `convert.py` (add helpers above `if __name__`)
- Create: `tests/test_pptx.py` (with a `make_pdf` helper reused by later tasks)

**Interfaces:**
- Produces in `convert.py`:
  - `clean_font_name(name: str) -> str`: drops a `ABCDEF+` subset prefix and anything from the first `-` or `,`; maps `Helvetica` to `Arial`, `Times` and `TimesNewRoman*` to `Times New Roman`, `Courier` to `Courier New`; otherwise returns what is left, or `Arial` if empty.
  - `rgb_from_int(color: int) -> tuple[int, int, int]`
  - `is_horizontal(dx: float, dy: float) -> bool`: true when the direction points left to right within 1 degree.
  - `xml_safe(text: str) -> str`: removes characters not allowed in XML 1.0 (everything below U+0020 except tab, newline, carriage return, plus U+FFFE and U+FFFF).
- Produces in `tests/test_pptx.py`: `make_pdf(path: str, pages: list) -> str` where each page is a callable `fn(page: pymupdf.Page) -> None` and the helper creates `pymupdf.open()`, calls `new_page(width=..., height=...)` per spec tuple `(width, height, fn)`, saves and returns `path`.

- [ ] **Step 1: Write failing tests** in `tests/test_pptx.py` (class `HelperTests`), importing `convert` after inserting the repo root into `sys.path`:
  - `test_clean_font_name`: `('ABCDEF+Arial-BoldMT','Arial')`, `('Helvetica-Bold','Arial')`, `('Times-Roman','Times New Roman')`, `('Courier','Courier New')`, `('Calibri','Calibri')`, `('','Arial')`.
  - `test_rgb_from_int`: `16711680` gives `(255,0,0)`; `0` gives `(0,0,0)`; `0x336699` gives `(51,102,153)`.
  - `test_is_horizontal`: `(1,0)` true, `(0.9999,0.01)` true, `(0,1)` false, `(-1,0)` false, `(0.9,0.4)` false.
  - `test_xml_safe`: `'a\x00b'` gives `'ab'`, `'tab\there'` unchanged, `'x\x0by'` gives `'xy'`, `'café 日本'` unchanged.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_pptx -v`. Expected: FAIL (`AttributeError` for the missing helpers).
- [ ] **Step 3: Implement the four helpers** in `convert.py` with the signatures above.
- [ ] **Step 4: Run again.** Expected: 4 tests PASS.
- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: helpers for PDF to PowerPoint"`

### Task 2: Convert pages to slides

**Files:**
- Modify: `convert.py` (new functions, `pptx` mode in `__main__`, usage text), `tests/test_pptx.py`

**Interfaces:**
- Consumes: Task 1 helpers and `make_pdf`.
- Produces in `convert.py`:
  - `encode_background(pix: pymupdf.Pixmap) -> tuple[bytes, str]`: PNG bytes and `'png'` (the JPEG rule is added in Task 3).
  - `horizontal_lines(page: pymupdf.Page) -> list[dict]`: from `page.get_text('dict')`, one entry per text line that reads left to right as displayed and has visible text after `xml_safe`: `{'raw_rect': pymupdf.Rect (page coordinates, for removal), 'rect': pymupdf.Rect (displayed coordinates, `raw_rect * page.rotation_matrix`), 'spans': list of the PyMuPDF span dicts with `text` passed through `xml_safe`}`. Direction is measured by transforming the line's `dir` with `page.rotation_matrix` (two points, subtract the translation).
  - `render_page(page, scale: float = 2.0) -> tuple[bytes, str]`: the plain page picture.
  - `render_page_without_text(page, lines: list[dict], scale: float = 2.0) -> tuple[bytes, str]`: works on a one-page copy (`pymupdf.open()` then `insert_pdf`), adds a redact annotation with `fill=False` over each line's `raw_rect`, calls `apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE, text=pymupdf.PDF_REDACT_TEXT_REMOVE)`, renders the copy, so the original `page` is never changed.
  - `to_pptx(input_pdf: str, output_pptx: str) -> None`: opens the PDF, slide size from the first page's `page.rect` (width and height in points times 12700), then per page adds a blank slide (layout 6), the background picture at the page's position (full slide for now), then one text box per line at `rect` (left, top, width of the rect, height of the rect) with `wrap` off, zero margins, one paragraph with one run per span carrying `font.name = clean_font_name(span['font'])`, `font.size = Pt(span['size'])`, `bold` from `span['flags'] & 16`, `italic` from `span['flags'] & 2`, colour `RGBColor(*rgb_from_int(span['color']))`. Saves to `output_pptx`, prints `OK: <path>`.
- `__main__` handles `mode == 'pptx'`.

- [ ] **Step 1: Write failing tests** (class `ConvertTests`; helper `convert_pdf(pages) -> pptx.Presentation` that builds a PDF with `make_pdf`, runs `convert.to_pptx`, and opens the result with python-pptx; helper `picture_of(slide)` returning the slide's picture shape; helper `pixmap_of(shape)` returning `pymupdf.Pixmap(shape.image.blob)`):
  - `test_one_slide_per_page_with_page_size`: two 400x300 pages gives 2 slides, `prs.slide_width == 400*12700`, `prs.slide_height == 300*12700`.
  - `test_text_becomes_editable_text_boxes`: page 400x300 with `insert_text((30,45),'Hello World',fontsize=20,fontname='helv',color=(1,0,0))` and `insert_text((30,120),'Second line bold',fontsize=14,fontname='hebo')`. The slide has a text shape with text `Hello World`: `left` within 12700 of `30*12700`, run size `Pt(20)`, colour `RGBColor(255,0,0)`, font name `Arial`, `word_wrap` false. The second shape has bold true and size `Pt(14)`.
  - `test_background_picture_has_no_text_but_keeps_graphics`: same page plus `draw_rect(Rect(20,20,380,60), fill=(0.8,0.9,1))`. One picture shape, `left == 0`, `top == 0`, width and height equal the slide. Pixmap is `800x600`. Pixel at `(200,80)` is within 3 of `(204,229,255)`. Count of pixels with `r>200 and g<60 and b<60` is 0 (the red text is gone).
  - `test_removing_text_keeps_a_photo_underneath`: page with a solid blue PNG inserted with `insert_image(Rect(0,0,400,300), stream=...)` and white text over it. The pixel at the text's centre in the picture is still blue (not white).
  - `test_odd_characters_do_not_crash`: text containing `'a\x0bb'` inserted via `insert_text`; conversion completes and a text shape exists.
  - Update nothing else. (A failing import counts as RED for `to_pptx`.)
- [ ] **Step 2: Run** `python3 -m unittest tests.test_pptx.ConvertTests -v`. Expected: FAIL (`to_pptx` not defined).
- [ ] **Step 3: Implement** `encode_background`, `horizontal_lines`, `render_page`, `render_page_without_text`, `to_pptx` and the `pptx` mode as specified.
- [ ] **Step 4: Run again.** Expected: all `ConvertTests` PASS, and `HelperTests` still PASS.
- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: convert PDF pages to editable slides"`

### Task 3: Edge cases

**Files:**
- Modify: `convert.py`, `tests/test_pptx.py`

**Interfaces:**
- Consumes: everything from Task 2.
- Changes: `encode_background` now returns `(bytes, 'png')` when the PNG is at most 800000 bytes, otherwise `(jpeg_bytes, 'jpg')` at quality 82 (`pix.tobytes('jpeg', jpg_quality=82)`); `to_pptx` places a picture with `add_picture` from a `BytesIO`, uses a page's own `fit = min(slide_w/page_w, slide_h/page_h)` and centers it (`ox = (slide_w - page_w*fit)/2`, same for `oy`) so mixed page sizes work, scales text positions, sizes and font size by `fit`, falls back to `render_page` with no text boxes when `render_page_without_text` raises, raises `Exception("This PDF is locked. Unlock it first, then convert it.")` when `doc.needs_pass`, and raises `Exception("This file could not be read as a PDF.")` when it cannot be opened or has no pages.

- [ ] **Step 1: Write failing tests** (class `EdgeCaseTests`):
  - `test_scanned_page_is_one_picture`: page with only an inserted PNG (green) and no text. One picture, zero text shapes, a green pixel in the picture.
  - `test_vertical_text_stays_in_the_picture`: horizontal `'across'` plus `insert_text(..., rotate=90)` `'upward'`. Only `'across'` is a text shape. The picture has dark pixels in the rotated text's area and none in the `'across'` area.
  - `test_rotated_page_with_readable_text_gets_text_boxes`: page 300x400, `insert_text((60,350),'vert90',fontsize=20,rotate=90)`, then `page.set_rotation(90)`. Slide is 400x300 points, a text shape `vert90` exists with `left` within `2*12700` of `50*12700` and `top` within `2*12700` of `38*12700`.
  - `test_mixed_page_sizes_fit_the_first_page`: page 1 is 400x300, page 2 is 200x150 with 12 pt text. Slide size is 400x300. The page 2 text run size is `Pt(24)` and its shape sits inside the slide.
  - `test_big_noisy_page_uses_jpeg`: page with a 1200x900 random-noise image. Picture blob starts with `ff d8`. A plain text page's picture starts with the PNG signature.
  - `test_falls_back_to_a_full_page_picture`: use `unittest.mock.patch('convert.render_page_without_text', side_effect=RuntimeError)`. Conversion succeeds, the slide has a picture and no text shapes, and the picture still contains red pixels from the red text.
  - `test_blank_page_gives_a_blank_slide`: empty page gives one slide, one picture, no text shapes.
  - `test_locked_pdf_gives_a_clear_error`: run `python3 convert.py pptx <locked> <out>` as a subprocess (locked file made with `pikepdf.Encryption(user='secret', owner='secret')`). Exit code 1, stderr contains `This PDF is locked`.
  - `test_corrupt_file_gives_a_clear_error`: file with bytes `b'not a pdf'`, subprocess exit code 1, stderr contains `could not be read`.
  - `test_forty_pages_convert`: 40 pages of text complete and give 40 slides.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_pptx.EdgeCaseTests -v`. Expected: FAIL.
- [ ] **Step 3: Implement the changes listed under Interfaces.** Skip text lines whose `rect` falls entirely outside the slide after scaling. A page whose `fit` differs from 1 still gets the picture at `(ox, oy, page_w*fit, page_h*fit)`.
- [ ] **Step 4: Run the whole suite** with `python3 -m unittest discover -s tests -v`. Expected: all PASS.
- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: handle scans, rotation, mixed sizes and bad files in PDF to PowerPoint"`

### Task 4: Server route, image and docs

**Files:**
- Modify: `server.js` (`MIME`, the `/convert/pptx` route near line 195, and the matching `/convert/word` and `/convert/excel` routes as the pattern), `Dockerfile`, `README.md`

**Interfaces:**
- Consumes: `convert.py pptx <in.pdf> <out.pptx>` from Tasks 2 and 3.
- Produces: `POST /convert/pptx` (multipart field `file`) answering like Word and Excel: streamed spaces, then JSON `{ok, filename, mime, data}`. `MIME.pptx = 'application/vnd.openxmlformats-officedocument.presentationml.presentation'`. Filename swaps `.pdf` for `.pptx`.

- [ ] **Step 1: Verification first.** Start the stub server (`npm install`, `PORT=3999 node server.js &`) and run `curl -s -F "file=@<pdf>;type=application/pdf" localhost:3999/convert/pptx`. Expected: the "coming soon" error (this proves the check can fail).
- [ ] **Step 2: Implement.** Replace the 501 stub with `app.post('/convert/pptx', checkApiKey, rateLimit, upload.single('file'), (req, res) => convertWithKeepAlive(req, res, 'pptx', 'pptx'))`, add the MIME entry, add `python-pptx pikepdf` to the Dockerfile `pip3 install` line (comment updated to say it serves Word, Excel, PowerPoint, Protect and Unlock), and rewrite `README.md`: endpoint table lists word, excel, pptx, encrypt, decrypt and ping; deploy section says the service is built from the `Dockerfile` (not LibreOffice); the front end URL lives in `CFG.SERVER_URL` in `js/core.js`; mention `python3 -m unittest discover -s tests`.
- [ ] **Step 3: Verify with the real route.** Restart the server and send a generated two-page PDF (text, a shape and an image). Expected: JSON with `"ok":true`, `filename` ending `.pptx`, the correct `mime`; decoding `data` and opening with python-pptx gives 2 slides with text shapes. Also send a PNG renamed `.pdf` with `type=image/png`: expected a 400 `PDF files only.` Then `node --check server.js`.
- [ ] **Step 4: Run the full suite** `python3 -m unittest discover -s tests -v`. Expected: all PASS. Remove `node_modules` and `package-lock.json` created for the check (they are not part of the change).
- [ ] **Step 5: Commit** `git add Dockerfile README.md server.js && git commit -m "feat: PDF to PowerPoint route, image dependencies and docs"` and push the branch.
