const test = require('node:test');
const assert = require('node:assert');
const { friendlyError, withoutSecrets } = require('../friendly-error');

test('passes on the last message convert.py wrote for people, without its marker', () => {
  const stderr = 'FutureWarning: fitz is deprecated\n[pptx] page 2: using a full page picture (boom)\nPDFSTUDIO_MESSAGE: This PDF is locked. Unlock it first, then convert it.\n';
  assert.strictEqual(friendlyError(stderr, new Error('Command failed: python3 /app/convert.py pptx /tmp/x'), 'pptx'), 'This PDF is locked. Unlock it first, then convert it.');
});

test('a raw Error line from Python or a library is never passed on', () => {
  assert.strictEqual(friendlyError("Error: 'NoneType' object has no attribute 'xref'\n", new Error('x'), 'encrypt'), "We couldn't protect this PDF. Please try again, or try a different file.");
});

test('a timeout gets a friendly message with no paths', () => {
  const err = Object.assign(new Error('Command failed: python3 /app/convert.py pptx /tmp/in.pdf /tmp/out.pptx'), { killed: true, signal: 'SIGTERM' });
  const msg = friendlyError('', err, 'pptx');
  assert.match(msg, /took too long/);
  assert.doesNotMatch(msg, /tmp|python3/);
});

test('anything else gets a plain message, never a command line', () => {
  const msg = friendlyError('some noise without an error line', new Error('Command failed: python3 /app/convert.py word /tmp/in.pdf'), 'word');
  assert.match(msg, /couldn't convert this PDF to Word/);
  assert.doesNotMatch(msg, /tmp|python3/);
});

test('a log line with a password in it is hidden whole, plain or as JSON', () => {
  const text = withoutSecrets('first\nbad: a"b\n{"user":"a\\"b"}\nlast', ['a"b', '']);
  assert.match(text, /^first\n\[line hidden.*\n\[line hidden.*\nlast$/);
});
