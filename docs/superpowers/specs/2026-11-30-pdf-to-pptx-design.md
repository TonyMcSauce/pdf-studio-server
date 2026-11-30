# PDF to PowerPoint: design

Date: 2026-11-30. Status: awaiting approval. Size: one feature, server only (the PDF Studio front end already calls `/convert/pptx`).

## Intent and why

The PowerPoint tool on the site shows "PDF to PowerPoint coming soon". Build it so a person can upload a PDF and get a deck whose text they can edit, while the slides still look like the PDF.

## What gets built

Each PDF page becomes one slide, sized to the page so that 1 PDF point equals 1 slide point (no scaling).

- **Text becomes real, editable text.** One text box per line of text, placed where the line is on the page, with the font name, size, bold, italic and colour taken from the PDF. Lines with mixed formatting keep it as runs inside one paragraph.
- **Everything else becomes a picture behind the text.** Photos, charts, shapes, table lines and backgrounds are rendered as one image per page with the text removed from it, so nothing appears twice.
- **Pages with no extractable text (scans)** become a full-page picture with no text boxes.
- If removing the text from the picture fails on a page, that page falls back to the full-page picture with no text boxes. A page is never left blank or doubled.

## Goals

- Slides look like the PDF at normal viewing size, and text can be clicked into and edited.
- Works one page at a time, so memory stays low enough for Render's free tier.
- Same response format as Word and Excel (streamed keep-alive, then JSON with base64 data), so the front end needs no change.

## Non-goals

- No OCR for scanned pages, no real PowerPoint tables or charts, no speaker notes, themes, animations or slide layouts.
- No front end change (the tool already exists and now also shows a preview).

## Anti-goals

- Text visible twice (a picture that still contains the words, with a text box on top).
- A deck that opens with a repair prompt in PowerPoint.
- A page that comes out blank.

## Constraints

- Server only: `convert.py` (new `pptx` mode), `server.js` (replace the 501 stub with the existing `convertWithKeepAlive` helper and add the pptx MIME type), `Dockerfile`, README.
- New dependency: `python-pptx`. PyMuPDF already arrives with `pdf2docx`.
- `Dockerfile` does not install `pikepdf`, which Protect and Unlock need. I will add it in the same change (found while checking the image).
- Existing limits stay: 100 MB upload, 3 minute client timeout, 180 second server timeout.

## Approaches considered

1. **Editable text over a text-free picture (chosen).** Best balance: editable and faithful. Cost: font and spacing are close to the original but not always identical.
2. **One picture per slide.** Most faithful and simplest, but nothing is editable, which is not what "PDF to PowerPoint" promises.
3. **Rebuild every element natively (shapes, tables, images).** Most editable, but fragile and far larger. Charts and table lines lose fidelity quickly.

## Calls I made (please check these)

- One text box per line, not per paragraph, so positions stay exact. The trade-off is that a paragraph is several boxes when edited.
- Background picture is rendered at 2x (144 DPI) as PNG. Text-free pages are mostly flat colour, so PNG stays small and sharp.
- Fonts keep the PDF's font name (without the subset prefix). PowerPoint substitutes a similar font if the viewer does not have it.
- Tests: a `unittest` file in the repo that builds sample PDFs with PyMuPDF (text, shapes, an image, a rotated page, a scanned-style page), converts them, and checks the slides with `python-pptx`. Plus a run of the real server route with curl.

## Left to the builder

Exact redaction call for removing text, the font-name cleanup rules, handling of rotated pages, and README corrections (it still describes LibreOffice and an old front end file).
