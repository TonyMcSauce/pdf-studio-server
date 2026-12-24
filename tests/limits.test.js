// The limit on requests must hold even when every request claims to be someone new.
const test = require('node:test');
const assert = require('node:assert');
const { EventEmitter } = require('node:events');
const { spawn } = require('node:child_process');
const path = require('node:path');
const { createLimiter, visitorOf, sameVisitor, LIMITS } = require('../limits');

const from = (headers = {}, remoteAddress = '10.0.0.9') => ({ headers, socket: { remoteAddress } });
function setup() {
  let clock = 1e6;
  const limiter = createLimiter(LIMITS, () => clock);
  const ask = req => {
    const res = Object.assign(new EventEmitter(), { code: 200, set() { return res; }, status(c) { res.code = c; return res; }, json(b) { res.body = b; } });
    limiter(req, res, () => {});
    return res;
  };
  return { limiter, ask, done: req => { const r = ask(req); r.emit('close'); return r; }, pass: ms => { clock += ms; } };
}

test('one visitor gets 20 a minute, and waiting the minute is enough', () => {
  const { done, pass } = setup(), me = from({ 'cf-connecting-ip': '203.0.113.5' });
  for (let i = 0; i < 20; i++) assert.strictEqual(done(me).code, 200);
  for (let i = 0; i < 5; i++) { const r = done(me); assert.strictEqual(r.code, 429); assert.match(r.body.error, /wait a minute/); assert.strictEqual(r.body.retry, true); }
  assert.strictEqual(done(from({ 'cf-connecting-ip': '203.0.113.6' })).code, 200);     // someone else is not affected
  pass(60001);
  assert.strictEqual(done(me).code, 200);
});

test('a made up X-Forwarded-For does not make a new visitor', () => {
  const { done } = setup();
  const codes = Array.from({ length: 21 }, (_, i) => done(from({ 'cf-connecting-ip': '203.0.113.5', 'x-forwarded-for': `1.2.3.${i}, 203.0.113.5` })).code);
  assert.deepStrictEqual([codes.slice(0, 20).every(c => c === 200), codes[20]], [true, 429]);
});

test('even when every header is invented, everyone together stays under the limit', () => {
  const { limiter, done } = setup();
  const invented = i => from({ 'cf-connecting-ip': `10.${i >> 8}.${i & 255}.1`, 'x-forwarded-for': `11.${i >> 8}.${i & 255}.1` });
  const codes = Array.from({ length: 2000 }, (_, i) => done(invented(i)).code);
  assert.strictEqual(codes.filter(c => c === 200).length, LIMITS.everyonePerMinute);
  assert.strictEqual(limiter.size(), LIMITS.everyonePerMinute);                        // the rest took no memory
});

test('jobs at once: 3 for one visitor, 6 for everyone, and a finished one makes room', () => {
  const { ask } = setup(), who = n => from({ 'cf-connecting-ip': `203.0.113.${n}` });
  const mine = [ask(who(1)), ask(who(1)), ask(who(1))];
  assert.match(ask(who(1)).body.error, /earlier files/);
  for (let n = 2; n < 5; n++) assert.strictEqual(ask(who(n)).code, 200);
  assert.match(ask(who(9)).body.error, /lot of people/);
  mine[0].emit('close'); mine[0].emit('close');                                        // counted once only
  assert.strictEqual(ask(who(9)).code, 200);
  assert.strictEqual(ask(who(8)).code, 429);
});

test('addresses: IPv6 neighbours are one visitor, nonsense is ignored', () => {
  assert.strictEqual(sameVisitor('2001:db8:1:2::1'), sameVisitor('2001:0db8:1:2:ffff:1:2:3'));
  assert.notStrictEqual(sameVisitor('2001:db8:1:2::1'), sameVisitor('2001:db8:1:3::1'));
  assert.strictEqual(sameVisitor('::ffff:203.0.113.5'), '203.0.113.5');
  assert.strictEqual(sameVisitor('::1'), '0:0:0:0::/64');
  assert.strictEqual(visitorOf(from({ 'x-forwarded-for': 'x'.repeat(5000) })), '10.0.0.9');
  assert.strictEqual(visitorOf(from({ 'x-forwarded-for': '198.51.100.7, 10.0.0.1' })), '198.51.100.7');
  assert.strictEqual(visitorOf(from({}, null)), 'unknown');
});

test('quiet visitors are forgotten, one with a job running is not', () => {
  const { limiter, ask, done, pass } = setup();
  done(from({ 'cf-connecting-ip': '203.0.113.1' })); ask(from({ 'cf-connecting-ip': '203.0.113.2' }));
  pass(60001); limiter.sweep();
  assert.strictEqual(limiter.size(), 1);
});

test('the real server: new addresses on every request do not get past the limit', async () => {
  const proc = spawn('node', [path.join(__dirname, '..', 'server.js')], { env: { ...process.env, API_KEY: '', PORT: '38431' }, stdio: 'ignore' });
  const base = 'http://127.0.0.1:38431';
  try {
    for (let i = 0; i < 50; i++) { try { await fetch(`${base}/ping`); break; } catch (_) { await new Promise(r => setTimeout(r, 100)); } }
    const codes = [];
    let last;
    for (let i = 0; i < LIMITS.everyonePerMinute + 10; i++) {
      last = await fetch(`${base}/encrypt`, { method: 'POST', headers: { Origin: 'https://tonymcsauce.github.io', 'X-Forwarded-For': `10.9.${i}.1` } });
      codes.push(last.status);
      if (i < LIMITS.everyonePerMinute + 9) await last.text();
    }
    assert.deepStrictEqual([codes.filter(c => c === 400).length, codes.filter(c => c === 429).length], [LIMITS.everyonePerMinute, 10]);
    assert.strictEqual(last.headers.get('access-control-allow-origin'), 'https://tonymcsauce.github.io');        // or the app could not read the message
    assert.strictEqual((await last.json()).ok, false);
    assert.strictEqual((await fetch(`${base}/ping`)).status, 200);                      // waking the server is never limited
  } finally { proc.kill(); }
});

test('every file the server needs is copied into the image Render builds', () => {
  const fs = require('node:fs'), root = path.join(__dirname, '..');
  const docker = fs.readFileSync(path.join(root, 'Dockerfile'), 'utf8');
  const needed = new Set(['server.js']);
  for (const f of needed) for (const [, m] of fs.readFileSync(path.join(root, f), 'utf8').matchAll(/require\('\.\/([^']+)'\)/g)) needed.add(m.endsWith('.js') ? m : `${m}.js`);
  assert.ok(needed.size >= 3);
  for (const f of needed) assert.match(docker, new RegExp(`^COPY .*\\b${f.replace('.', '\\.')}\\b`, 'm'), `${f} is missing from the Dockerfile`);
});
