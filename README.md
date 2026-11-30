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

Send the PDF as multipart form data in a field called `file`. Protect uses `userPassword` and `ownerPassword`, Unlock uses `password`. Responses are JSON with the result as base64 in `data`, and spaces are sent while it works so Render's proxy does not time out.

## How PDF to PowerPoint works

Each page becomes one slide. Lines of text become real, editable text boxes in the same place, with the same font, size, bold, italic and colour. Everything else (photos, charts, shapes, backgrounds) is one picture behind the text, drawn without the text so nothing appears twice. Scanned pages have no text, so they become a full-page picture.

A deck has one slide size: the first page's. Pages of other sizes are scaled to fit and centered.

A few things deliberately stay in the picture instead of becoming text boxes: text that is slanted or vertical (watermarks, rotated labels), form field values, and any line it overlaps. A scanned PDF's hidden text layer is ignored. If a page cannot be converted with editable text, it becomes a plain picture, and files over 150 pages are asked to be split first.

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

This runs the Node tests for the error messages and the Python tests for the conversions. The Python tests need `pymupdf`, `python-pptx` and `pikepdf` installed with pip.
