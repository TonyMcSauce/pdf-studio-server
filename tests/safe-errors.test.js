// Nothing technical, and never a password, may reach the person or the server log.
// One server runs with a fake python3 that misbehaves on demand, another with the real convert.py.
const test = require('node:test');
const assert = require('node:assert');
const { spawn, execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'safe-errors-'));
const at = name => path.join(dir, name);
const SECRET = 'Tr0ub4dor-secret';
const TECHNICAL = /python|convert\.py|command failed|traceback|\/tmp|\/var|errno|exception|<html|<!doctype|undefined|\.pdf\b/i;
const servers = [];

async function startServer(port, env = {}) {
  const s = { base: `http://127.0.0.1:${port}`, log: '' };
  s.proc = spawn('node', [path.join(__dirname, '..', 'server.js')], { env: { ...process.env, API_KEY: '', LIMIT_PER_MINUTE: '1000', ...env, PORT: String(port) }, stdio: ['ignore', 'pipe', 'pipe'] });
  servers.push(s.proc);
  s.proc.stdout.on('data', d => { s.log += d; });
  s.proc.stderr.on('data', d => { s.log += d; });
  for (let i = 0; i < 50; i++) {
    if (s.proc.exitCode !== null) throw new Error(`the server stopped at once: ${s.log}`);      // for example: the port is taken by an older run
    try { await fetch(`${s.base}/ping`); if (/running on port/.test(s.log)) return s; } catch (_) {}
    await new Promise(r => setTimeout(r, 100));
  }
  throw new Error('server did not start');
}

let fake, real, visitor = 0;
test.before(async () => {
  // How the fake python3 behaves is read from a file on every run. It always notes its arguments.
  fs.mkdirSync(at('bin'));
  fs.writeFileSync(at('bin/python3'), `#!/bin/sh
printf '%s\\n' "$@" > "${at('args')}"
case "$(cat "${at('behaviour')}")" in
  silent) exit 1 ;;
  timeout) kill -TERM $$ ;;
  killed) kill -KILL $$ ;;
  echo) echo "Error: KeyError at /tmp/x.py" >&2
        case "$2" in encrypt|decrypt) if [ $# -gt 4 ]; then echo "$5" >&2; else cat >&2; fi ;; esac
        exit 1 ;;
  nothing) exit 0 ;;
esac
`, { mode: 0o755 });
  execFileSync('python3', ['-c', `
import pymupdf, pikepdf, sys
folder = sys.argv[1]
d = pymupdf.open(); p = d.new_page()
p.insert_text((72, 100), 'Original headline', fontsize=14, fontname='helv')
d.save(folder + '/plain.pdf')
with pikepdf.open(folder + '/plain.pdf') as pdf:
    pdf.save(folder + '/locked.pdf', encryption=pikepdf.Encryption(user='${SECRET}', owner='${SECRET}', R=6))
    pdf.save(folder + '/spaced.pdf', encryption=pikepdf.Encryption(user=' both ends ', owner=' both ends ', R=6))
open(folder + '/damaged.pdf', 'wb').write(open(folder + '/plain.pdf', 'rb').read()[:300])
open(folder + '/empty.pdf', 'wb').write(b'')
`, dir]);
  fake = await startServer(38421, { PATH: `${at('bin')}:${process.env.PATH}` });
  real = await startServer(38422);
});
test.after(() => { servers.forEach(p => p.kill()); fs.rmSync(dir, { recursive: true, force: true }); });

// Each request comes from its own address, so the limit per visitor stays out of the way. The total for everyone is raised in startServer
async function send(server, route, fields = {}, file = 'plain.pdf') {
  const f = new FormData();
  if (file) f.append('file', new Blob([Buffer.isBuffer(file) ? file : fs.readFileSync(at(file))], { type: 'application/pdf' }), 'in.pdf');
  Object.entries(fields).forEach(([k, v]) => f.append(k, v));
  const res = await fetch(server.base + route, { method: 'POST', body: f, headers: { 'X-Forwarded-For': `10.0.0.${++visitor}`, Origin: 'https://tonymcsauce.github.io' } });
  const raw = (await res.text()).trim();
  let json;
  try { json = JSON.parse(raw); } catch (_) { assert.fail(`not JSON: ${raw.slice(0, 200)}`); }
  return { res, raw, json };
}
function assertKind({ res, raw, json }, want, keys = ['error', 'ok']) {
  assert.strictEqual(json.ok, false);
  assert.deepStrictEqual(Object.keys(json).sort(), keys);
  assert.doesNotMatch(raw, TECHNICAL);
  assert.doesNotMatch(json.error, /[\u2013\u2014!]| - /);
  assert.ok(json.error.length > 10, 'the message should say something');
  assert.strictEqual(res.headers.get('access-control-allow-origin'), 'https://tonymcsauce.github.io');
  if (want) assert.match(json.error, want);
}

const REDACT = { redactions: JSON.stringify([{ page: 0, bbox: [60, 80, 300, 110], color: '#000000' }]) };
const ROUTES = [
  ['/convert/word', {}, /couldn't convert this PDF to Word/],
  ['/convert/excel', {}, /couldn't convert this PDF to Excel/],
  ['/convert/pptx', {}, /couldn't convert this PDF to PowerPoint/],
  ['/encrypt', { userPassword: SECRET, ownerPassword: SECRET + '-owner' }, /couldn't protect this PDF/],
  ['/decrypt', { password: SECRET }, /couldn't unlock this PDF/],
  ['/edit-text/extract', {}, /couldn't find the text/],
  ['/edit-text/apply', { edits: JSON.stringify([{ page: 0, bbox: [60, 80, 300, 110], newText: 'x' }]) }, /couldn't apply your text changes/],
  ['/redact/apply', REDACT, /couldn't redact this PDF/],
  ['/edit-pdf/lines', {}, /couldn't find the text/],
  ['/edit-pdf/apply', { edits: '[]', ...REDACT }, /couldn't apply your changes/],
];

for (const [behaviour, want] of [['silent'], ['echo'], ['nothing'], ['timeout', /took too long/], ['killed', /too much for the server/]]) {
  test(`a job that fails (${behaviour}) gives a plain message on every route and never shows a password`, async () => {
    fs.writeFileSync(at('behaviour'), behaviour);
    for (const [route, fields, fallback] of ROUTES) {
      fake.log = '';
      const reply = await send(fake, route, fields);
      assert.ok(!reply.raw.includes(SECRET), `${route} echoed the password: ${reply.raw}`);
      assertKind(reply, want || fallback);
      assert.ok(!fs.readFileSync(at('args'), 'utf8').includes(SECRET), `${route} put the password on the command line`);
      for (let i = 0; i < 40 && !/failed/i.test(fake.log); i++) await new Promise(r => setTimeout(r, 25));
      assert.match(fake.log, /failed/i, `${route} should leave a trace in the server log`);
      assert.ok(!fake.log.includes(SECRET), `${route} logged the password`);
      if (behaviour === 'echo') assert.match(fake.log, /KeyError at/, 'the log keeps the technical detail');
    }
  });
}

test('a job that ends without reading a long password does not take the server down', async () => {
  fs.writeFileSync(at('behaviour'), 'silent');
  assertKind(await send(fake, '/encrypt', { userPassword: 'x'.repeat(900000) }), /couldn't protect this PDF/);
  assert.strictEqual((await (await fetch(`${fake.base}/ping`)).json()).ok, true);
});

// ── With the real convert.py ──
const protect = async (fields, file) => {
  const { json } = await send(real, '/encrypt', fields, file);
  assert.strictEqual(json.ok, true, json.error);
  assert.strictEqual(json.filename, 'protected.pdf');
  assert.strictEqual(json.mime, 'application/pdf');
  return Buffer.from(json.data, 'base64');
};
const unlock = (bytes, password) => send(real, '/decrypt', { password }, bytes);
const textOf = bytes => {
  fs.writeFileSync(at('out.pdf'), bytes);
  return execFileSync('python3', ['-c', 'import pymupdf,sys; d = pymupdf.open(sys.argv[1]); assert not d.is_encrypted; print(d[0].get_text())', at('out.pdf')]).toString();
};

test('protect then unlock works with every kind of password', async () => {
  for (const pwd of ['simple', '-dash', '--password=x', 'pässwörd 日本 🔑', `quote " ' \\ $(id) \`x\``, '{"user": "x"}', 'in the middle', '-']) {
    const bytes = await protect({ userPassword: pwd });
    assertKind(await unlock(bytes, 'wrong'), /^Incorrect password\.$/);
    assertKind(await unlock(bytes, ''), /^Incorrect password\.$/);
    const { json } = await unlock(bytes, pwd);
    assert.strictEqual(json.ok, true, `${pwd}: ${json.error}`);
    assert.strictEqual(json.filename, 'unlocked.pdf');
    assert.match(textOf(Buffer.from(json.data, 'base64')), /Original headline/);
  }
});

test('spaces around a password are handled as before', async () => {
  const trimmed = await protect({ userPassword: '  padded  ' });
  for (const typed of ['padded', '  padded  ']) assert.strictEqual((await unlock(trimmed, typed)).json.ok, true, typed);
  const spaced = fs.readFileSync(at('spaced.pdf'));                 // protected elsewhere, with real spaces in the password
  assert.strictEqual((await unlock(spaced, ' both ends ')).json.ok, true);
  assertKind(await unlock(spaced, 'both ends'), /^Incorrect password\.$/);
  assertKind(await send(real, '/encrypt', { userPassword: '   ' }), /password/i);
});

test('a password longer than a PDF can hold is refused, as no one could open the file again', async () => {
  assertKind(await send(real, '/encrypt', { userPassword: '\u5bc6'.repeat(43) }), /too long/);
  const longest = 'x'.repeat(127);
  assert.match(textOf(Buffer.from((await unlock(await protect({ userPassword: longest }), longest)).json.data, 'base64')), /\w/);
});

test('the owner password is separate when given and is the user password when not', async () => {
  const both = await protect({ userPassword: 'reader', ownerPassword: 'öwner' });
  for (const pwd of ['reader', 'öwner']) assert.strictEqual((await unlock(both, pwd)).json.ok, true, pwd);
  for (const ownerPassword of ['', '   ']) {
    const one = await protect({ userPassword: 'reader', ownerPassword });
    assert.strictEqual((await unlock(one, 'reader')).json.ok, true);
    assertKind(await unlock(one, ''), /^Incorrect password\.$/);     // an empty owner password would let anyone in
  }
});

test('a locked, damaged or empty file is explained on every route', async () => {
  for (const [route, fields] of ROUTES) {
    if (route !== '/decrypt') assertKind(await send(real, route, fields, 'locked.pdf'), route === '/encrypt' ? /already has a password/ : /is locked\. Unlock it first/);
    for (const file of ['damaged.pdf', 'empty.pdf']) assertKind(await send(real, route, fields, file), /could not be read as a PDF/);
  }
  assert.ok(!real.log.includes(SECRET));
});

test('changes the job cannot understand get a plain message', async () => {
  for (const edits of ['[{}]', '{"a":1}', '[{"page":99,"bbox":[0,0,9,9]}]', 'null']) assertKind(await send(real, '/edit-text/apply', { edits }));
  assertKind(await send(real, '/redact/apply', { redactions: '[{"page":0}]' }), /couldn't redact/);
  for (const [route, field] of [['/edit-text/apply', 'edits'], ['/redact/apply', 'redactions'], ['/edit-pdf/apply', 'edits']]) {
    const reply = await send(real, route, { [field]: '{nope' });
    assert.strictEqual(reply.res.status, 400);
    assertKind(reply);
  }
});

// ── Requests that fail before a job starts ──
test('a request refused before any job starts is still JSON with CORS headers', async () => {
  const headers = { Origin: 'https://tonymcsauce.github.io', 'X-Forwarded-For': '10.1.0.1' };
  const raw = async (route, init) => {
    const res = await fetch(real.base + route, { method: 'POST', ...init, headers: { ...headers, ...init.headers } });
    const text = await res.text();
    return { res, raw: text, json: JSON.parse(text) };
  };
  const cases = [
    [400, /No file/, () => send(real, '/encrypt', {}, null)],
    [400, /try/, async () => { const f = new FormData(); f.append('other', new Blob(['x']), 'x.pdf'); return raw('/encrypt', { body: f }); }],
    [400, /try/, () => raw('/decrypt', { body: '--b\r\nContent-Disposition: form-data; name="fi', headers: { 'Content-Type': 'multipart/form-data; boundary=b' } })],
    [400, /try/, () => raw('/decrypt', { body: 'x', headers: { 'Content-Type': 'multipart/form-data' } })],
    [400, /try/, () => raw('/encrypt', { body: '{bad', headers: { 'Content-Type': 'application/json' } })],
    [413, /fewer/, () => send(real, '/edit-pdf/apply', { edits: 'x'.repeat(1100000) })],
    [404, /./, () => raw('/no-such-thing', { body: '' })],
  ];
  for (const [status, want, run] of cases) {
    const reply = await run();
    assert.strictEqual(reply.res.status, status, reply.raw);
    assertKind(reply, want);
  }
});

test('a file over 100 MB is refused with a clear message', async () => {
  const reply = await send(real, '/convert/word', {}, Buffer.alloc(100 * 1024 * 1024 + 1));
  assert.strictEqual(reply.res.status, 413);
  assertKind(reply, /100 MB/);
});

test('an unexpected error inside a route is JSON too', async () => {
  const f = new FormData();
  f.append('file', new Blob([fs.readFileSync(at('plain.pdf'))], { type: 'application/pdf' }), 'in.pdf');
  f.append('userPassword[a]', 'x');                                  // arrives as an object, not text
  const res = await fetch(`${real.base}/encrypt`, { method: 'POST', body: f, headers: { Origin: 'https://tonymcsauce.github.io', 'X-Forwarded-For': '10.1.0.2' } });
  const raw = await res.text();
  assert.strictEqual(res.status, 500);
  assertKind({ res, raw, json: JSON.parse(raw) });
});

test('too many requests and a missing key read like a person wrote them', async () => {
  let reply;
  for (let i = 0; i < 21; i++) {
    const res = await fetch(`${real.base}/encrypt`, { method: 'POST', headers: { Origin: 'https://tonymcsauce.github.io', 'X-Forwarded-For': '10.1.0.3' } });
    const raw = await res.text();
    reply = { res, raw, json: JSON.parse(raw) };
  }
  assert.strictEqual(reply.res.status, 429);
  assertKind(reply, /wait a minute/, ['error', 'ok', 'retry']);           // retry: the app offers Try again
  const keyed = await startServer(38423, { API_KEY: 'k' });
  reply = await send(keyed, '/encrypt', { userPassword: 'x' });
  assert.strictEqual(reply.res.status, 401);
  assertKind(reply);
});
