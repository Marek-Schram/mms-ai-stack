// Talk and draw, the arithmetic: where the voice is cut, and the WAV file for Handy. No page in here.
"use strict";
const WINDOW = 0.05; // seconds
const NEAR = 1; // a cut may move this many seconds to find a pause

function loudness(samples, from, to) {
  let sum = 0;
  for (let i = from; i < to; i++) sum += samples[i] * samples[i];
  return Math.sqrt(sum / Math.max(1, to - from));
}

// The quietest moment near `at`, so that a cut does not split a word.
function pause(samples, rate, at) {
  const size = Math.round(WINDOW * rate);
  const from = Math.max(0, Math.round((at - NEAR) * rate));
  const to = Math.min(samples.length, Math.round((at + NEAR) * rate));
  let best = Math.min(samples.length, Math.round(at * rate));
  let least = Infinity;
  for (let i = from; i + size <= to; i += size) {
    const now = loudness(samples, i, i + size);
    if (now < least) { least = now; best = i + Math.round(size / 2); }
  }
  return best;
}

// One [from, to] per drawing, up to the moment he pressed Continue, then the rest.
function pieces(samples, rate, ends) {
  let last = 0;
  const out = ends.map((at) => {
    const from = last;
    last = Math.max(last, pause(samples, rate, at));
    return [from, last];
  });
  return [...out, [last, samples.length]];
}

function hasVoice(samples) {
  const size = 1600;
  for (let i = 0; i + size <= samples.length; i += size) if (loudness(samples, i, i + size) > 0.003) return true;
  return false;
}

function wav(samples, rate) {
  const view = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const word = (at, letters) => [...letters].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  word(0, "RIFF"); view.setUint32(4, 36 + samples.length * 2, true); word(8, "WAVEfmt ");
  view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  word(36, "data"); view.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(44 + i * 2, s < 0 ? s * 32768 : s * 32767, true);
  }
  return view.buffer;
}

if (typeof module !== "undefined") module.exports = { pieces, hasVoice, wav };
