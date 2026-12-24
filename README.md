# PDF Studio Server

The small companion service behind the server tools in [PDF Studio](https://github.com/TonyMcSauce/PDF_Studio): PDF to Word, Excel and PowerPoint, Protect and Unlock, Edit Text and true Redact. Files are processed in memory and deleted as soon as the result is sent back.

## Endpoints

| Method | URL | What it does |
|--------|-----|--------------|
| GET | `/` | Health check |
| GET | `/ping` | Wakes the server (Render's free tier sleeps) |
| POST | `/convert/word` | PDF to DOCX |
| POST | `/convert/excel` | PDF to XLSX |
| POST | `/convert/pptx` | PDF to PPTX |
| POST | `/encrypt` | Add a password (AES-256) |
| POST | `/decrypt` | Remove a password you know |
| POST | `/edit-text/extract` | List the editable text in a PDF |
| POST | `/edit-text/apply` | Replace text, removing the old text for real |
| POST | `/redact/apply` | Remove content permanently, not just paint over it |
| POST | `/edit-pdf/lines` | List every text line with its font, size, colour and whether it can be edited (used by the Edit PDF workspace) |
| POST | `/edit-pdf/apply` | Apply text edits, then redactions, in one request, and report what happened |

Send the PDF as multipart form data in a field called `file`. Protect uses `userPassword` and `ownerPassword`, Unlock uses `password`. Responses are JSON with the result as base64 in `data`, and spaces are sent while it works so Render's proxy does not time out.

## How PDF to PowerPoint works

Each page becomes one slide. Lines of text become real, editable text boxes in the same place, with the same font, size, bold, italic and colour. Everything else (photos, charts, shapes, backgrounds) is one picture behind the text, drawn without the text so nothing appears twice. Scanned pages have no text, so they become a full-page picture.

A deck has one slide size: the first page's. Pages of other sizes are scaled to fit and centered.

A few things deliberately stay in the picture instead of becoming text boxes: text that is slanted or vertical (watermarks, rotated labels), form field values, and any line it overlaps. A scanned PDF's hidden text layer is ignored.

Text that a PDF hides under a solid black box (a "redaction" drawn over the words, which leaves the words in the file) is not brought back: the letters under a nearly black, fully opaque rectangle drawn after them are left out of the slide, and the box stays in the picture. White text on a dark banner, a box drawn before the text, and boxes that are not black or not fully opaque are left alone.

Lines that mix left to right and right to left text keep the page's own order. Each right to left run is in reading order, the runs stay in their on-screen order, and PowerPoint's own display ordering shows the line as the page did. If a page cannot be converted with editable text, it becomes a plain picture, and files over 150 pages are asked to be split first.

## How Edit PDF works

The workspace asks `/edit-pdf/lines` for the editable lines, then sends the file with its edits (`edits`, a JSON list of `{id, page, newText, size, color, bold, italic}`) and redactions (`redactions`, a JSON list of `{id, page, bbox, color}`) to `/edit-pdf/apply`. The server finds each line again by its id, so it never trusts coordinates from the caller.

- **Fonts.** Each edited line gets one font. The page's own font is used only when it is embedded in full and has every letter; fonts exported as subsets (most Word and Google files) cannot be extended, so the line uses a metric-compatible open font instead: Arial and Helvetica to Liberation Sans, Times New Roman to Liberation Serif, Courier New to Liberation Mono, Calibri to Carlito, Cambria to Caladea. Any other family gets the open font for its kind (sans, serif or monospace), then DejaVu, which covers the most letters. Letters no available font has are listed in the report as `missing`. The built-in Helvetica, Times or Courier are used only if no font files are installed. Bold and italic always use the substitute font's variant.
- **Fit.** New text may run into free space to its right, up to 18 points from the page edge or the next text or picture. Otherwise it shrinks to fit, never below 80% of the original size. If it still does not fit, that edit is skipped and the old text stays.
- **Removal.** The old text is removed from the page, not covered. Redactions remove text, blank the pixels of pictures under the box, and remove touching line art. Pages are never flattened.
- **Coordinates.** Redaction boxes are in the page as it is displayed (the size `/edit-pdf/lines` reports), also on pages with a rotation.
- **Not editable.** Lines on pages with a rotation, vertical lines and right to left lines come back with `editable: false` and a `reason`.
- **Report.** `/edit-pdf/apply` replies with `report`, one entry per edit: `status` (`applied` or `skipped`), `fontSource` (`page`, `substitute` or `builtin`), `fontName`, `missing` letters, `scale`, `reason` and a short `note`.

## Limits

Each visitor can start 20 requests a minute and run 3 at once. Everyone together can start 90 a minute and run 6 at once, whatever address a request claims to come from. Past that the answer is a 429 with a plain message and `retry: true`. The numbers live in `limits.js`. On a bigger server, raise the totals with `LIMIT_PER_MINUTE` and `LIMIT_AT_ONCE`.

## Deploy on Render

The service is built from the `Dockerfile` on the `main` branch. It installs Node, Python and the Python tools the conversions use (pdf2docx, openpyxl, python-pptx, pikepdf and PyMuPDF). Create a Web Service on Render from this repository using the Docker runtime. The first deploy takes a few minutes.

Copy the service URL into `CFG.SERVER_URL` in `js/core.js` in the PDF Studio front end.

## Notes

- The free tier sleeps after 15 minutes without traffic, so the first request after a pause takes about 30 seconds.
- Maximum file size is 100 MB.
- `API_KEY` can be set in the environment to require an `X-API-Key` header, but the PDF Studio front end does not send one. Leave it unset unless you add that to the front end.

## Licence

This server is licensed under the GNU Affero General Public License v3.0 (see `LICENSE`). It uses PyMuPDF, which is available under the AGPL-3.0 or a commercial licence from Artifex, and this project uses it under the AGPL-3.0. If you run a modified version of this server for others over a network, the AGPL asks you to offer them your source too. Other dependencies are permissively licensed or compatible: pdf2docx, python-pptx, openpyxl and pdfplumber (MIT), pikepdf (MPL-2.0), and Express, multer and cors (MIT). The PDF Studio front end is a separate program that talks to this server over HTTP and has its own licence.

## Tests

```bash
npm test
```

This runs the Node tests for the routes and error messages and the Python tests for the conversions. The Python tests need `pymupdf`, `python-pptx` and `pikepdf` installed with pip.
