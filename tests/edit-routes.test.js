const test = require('node:test');
const assert = require('node:assert');
const { spawn, execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const PORT = 38417;
const BASE = `http://127.0.0.1:${PORT}`;
let server, pdf;

test.before(async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'editroutes-'));
  pdf = path.join(dir, 'in.pdf');
  execFileSync('python3', ['-c', `
import pymupdf, sys
d = pymupdf.open(); p = d.new_page()
p.insert_text((72, 100), 'Original headline', fontsize=14, fontname='helv')
p.insert_text((72, 300), 'Other text', fontsize=11, fontname='helv')
d.save(sys.argv[1])
`, pdf]);
  server = spawn('node', [path.join(__dirname, '..', 'server.js')], { env: { ...process.env, PORT: String(PORT), API_KEY: '' }, stdio: 'ignore' });
  for (let i = 0; i < 50; i++) {
    try { await fetch(`${BASE}/ping`); return; } catch (_) { await new Promise(r => setTimeout(r, 100)); }
  }
  throw new Error('server did not start');
});
test.after(() => { if (server) server.kill(); });

const form = (fields, file = pdf, type = 'application/pdf') => {
  const f = new FormData();
  f.append('file', new Blob([fs.readFileSync(file)], { type }), 'in.pdf');
  Object.entries(fields || {}).forEach(([k, v]) => f.append(k, v));
  return f;
};
const post = async (route, body) => JSON.parse((await (await fetch(BASE + route, { method: 'POST', body })).text()).trim());

test('lines_returns_the_line', async () => {
  const json = await post('/edit-pdf/lines', form());
  assert.strictEqual(json.ok, true);
  const line = json.result.pages[0].lines[0];
  assert.strictEqual(line.text, 'Original headline');
  assert.strictEqual(line.id, 'p0l0');
  assert.strictEqual(line.editable, true);
});

test('apply_returns_edited_pdf_and_report', async () => {
  const edits = [{ id: 'p0l0', page: 0, newText: 'Replaced headline' }];
  const json = await post('/edit-pdf/apply', form({ edits: JSON.stringify(edits), redactions: '[]' }));
  assert.strictEqual(json.ok, true);
  assert.strictEqual(json.mime, 'application/pdf');
  assert.strictEqual(json.report[0].status, 'applied');
  const out = path.join(os.tmpdir(), 'edit-routes-out.pdf');
  fs.writeFileSync(out, Buffer.from(json.data, 'base64'));
  const text = execFileSync('python3', ['-c', 'import pymupdf,sys; print(pymupdf.open(sys.argv[1])[0].get_text())', out]).toString();
  assert.ok(text.includes('Replaced headline'));
  assert.ok(!text.includes('Original headline'));
  assert.ok(text.includes('Other text'));
});

test('apply_with_a_redaction_removes_that_text', async () => {
  const redactions = [{ id: 'r1', page: 0, bbox: [60, 280, 300, 310], color: '#000000' }];
  const json = await post('/edit-pdf/apply', form({ edits: '[]', redactions: JSON.stringify(redactions) }));
  assert.strictEqual(json.ok, true);
  const out = path.join(os.tmpdir(), 'edit-routes-red.pdf');
  fs.writeFileSync(out, Buffer.from(json.data, 'base64'));
  const text = execFileSync('python3', ['-c', 'import pymupdf,sys; print(pymupdf.open(sys.argv[1])[0].get_text())', out]).toString();
  assert.ok(!text.includes('Other text'));
  assert.ok(text.includes('Original headline'));
});

test('apply_rejects_invalid_edits_json_with_400', async () => {
  const res = await fetch(`${BASE}/edit-pdf/apply`, { method: 'POST', body: form({ edits: '{not json', redactions: '[]' }) });
  assert.strictEqual(res.status, 400);
});

test('non_pdf_upload_is_rejected_with_400', async () => {
  const res = await fetch(`${BASE}/edit-pdf/lines`, { method: 'POST', body: form({}, pdf, 'text/plain') });
  assert.strictEqual(res.status, 400);
});

test('unknown_page_index_reports_skipped_not_500', async () => {
  const edits = [{ id: 'p0l0', page: 9, newText: 'x' }];
  const res = await fetch(`${BASE}/edit-pdf/apply`, { method: 'POST', body: form({ edits: JSON.stringify(edits), redactions: '[]' }) });
  assert.strictEqual(res.status, 200);
  const json = JSON.parse((await res.text()).trim());
  assert.strictEqual(json.ok, true);
  assert.strictEqual(json.report[0].status, 'skipped');
});
