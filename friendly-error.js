// Turns what the Python converter printed into a short message a person can act on.
// The full stderr still goes to the server log; it never reaches the browser.
function friendlyError(stderr, err) {
  if (err && (err.killed || err.signal === 'SIGTERM')) {
    return 'This file took too long to convert. Try a smaller file or fewer pages.';
  }
  const lines = String(stderr || '').split('\n').map(l => l.trim()).filter(Boolean);
  const last = [...lines].reverse().find(l => /^Error:/.test(l));
  if (last) return last.replace(/^Error:\s*/, '');
  return 'The conversion failed. Please try again, or try a different file.';
}

module.exports = { friendlyError };
