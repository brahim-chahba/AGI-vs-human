// Small synthesized cues for the projector (no audio files). Muted with M.
let ctx: AudioContext | null = null;
let muted = localStorage.getItem("bt_muted") === "1";

export function isMuted() { return muted; }
export function toggleMute() { muted = !muted; localStorage.setItem("bt_muted", muted ? "1" : "0"); return muted; }

function ac(): AudioContext | null {
  if (muted) return null;
  try {
    ctx ??= new AudioContext();
    if (ctx.state === "suspended") void ctx.resume();
    return ctx;
  } catch { return null; }
}

function tone(freq: number, start: number, dur: number, type: OscillatorType = "sine", gain = 0.08) {
  const a = ac();
  if (!a) return;
  const o = a.createOscillator();
  const g = a.createGain();
  o.type = type;
  o.frequency.value = freq;
  g.gain.setValueAtTime(0, a.currentTime + start);
  g.gain.linearRampToValueAtTime(gain, a.currentTime + start + 0.01);
  g.gain.exponentialRampToValueAtTime(0.0001, a.currentTime + start + dur);
  o.connect(g).connect(a.destination);
  o.start(a.currentTime + start);
  o.stop(a.currentTime + start + dur + 0.05);
}

export const sfx = {
  tick: () => tone(880, 0, 0.08, "square", 0.03),
  go: () => { tone(523, 0, 0.12); tone(784, 0.1, 0.2); },
  lock: () => { tone(392, 0, 0.15, "triangle"); tone(262, 0.12, 0.3, "triangle"); },
  reveal: () => { tone(523, 0, 0.14); tone(659, 0.12, 0.14); tone(784, 0.24, 0.35); },
  join: () => tone(1046, 0, 0.06, "sine", 0.03),
  fanfare: () => { [523, 659, 784, 1046].forEach((f, i) => tone(f, i * 0.13, 0.4, "triangle", 0.07)); },
};
