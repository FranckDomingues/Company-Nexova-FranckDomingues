/* global console, performance */
// Per-keystroke cost in the outbound form: assets.find(...) vs memoized Map lookup (index built once per load).
for (const n of [6, 2000, 20000]) {
  const assets = Array.from({ length: n }, (_, i) => ({ id: i + 1, name: `Asset ${i + 1}`, current_stock: i % 50 }));
  const target = String(n); // worst case: last asset selected
  const keystrokes = 10000;
  let t = performance.now();
  for (let k = 0; k < keystrokes; k++) assets.find(a => String(a.id) === target);
  const scan = (performance.now() - t) / keystrokes;
  t = performance.now();
  const index = new Map(assets.map(a => [String(a.id), a]));
  const build = performance.now() - t;
  t = performance.now();
  for (let k = 0; k < keystrokes; k++) index.get(target);
  const lookup = (performance.now() - t) / keystrokes;
  console.log(`${String(n).padStart(6)} assets: find ${(scan * 1000).toFixed(1)} µs/keystroke | memo lookup ${(lookup * 1000).toFixed(3)} µs/keystroke | index build ${build.toFixed(2)} ms once per load`);
}
