// Screenshot a running Streamlit app over the Chrome DevTools Protocol.
// Uses Node 22's built-in fetch and WebSocket, so nothing needs installing.
//
//   node docs/capture_screenshots.cjs <url> <out.png> [tab index]
//   e.g. node docs/capture_screenshots.cjs http://127.0.0.1:8765 docs/tab-b.png 1
//
// Chrome must already be running with a debug port, e.g.
//   "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
//     --headless=new --remote-debugging-port=9222 \
//     --user-data-dir=/tmp/chrome-shot-profile about:blank
const PORT = 9222;
const URL_ARG = process.argv[2] || "http://127.0.0.1:8765";
const OUT = process.argv[3] || "/tmp/shot.png";
const TAB_INDEX = process.argv[4] === undefined ? null : Number(process.argv[4]);
const fs = require("node:fs");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  const target = await (await fetch(`http://127.0.0.1:${PORT}/json/new?about:blank`, { method: "PUT" })).json();
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  let id = 0;
  const pending = new Map();
  ws.addEventListener("message", (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  });
  await new Promise((r) => ws.addEventListener("open", r));
  const send = (method, params = {}) => new Promise((resolve) => {
    const i = ++id; pending.set(i, resolve); ws.send(JSON.stringify({ id: i, method, params }));
  });
  const ev = async (expression) => {
    const { result } = await send("Runtime.evaluate", { expression, returnByValue: true });
    return result?.result?.value;
  };
  const viewport = async (h) => send("Emulation.setDeviceMetricsOverride", {
    width: 1560, height: h, deviceScaleFactor: 2, mobile: false,
  });

  await send("Page.enable");
  await send("Runtime.enable");
  await send("Emulation.setEmulatedMedia", {
    features: [{ name: "prefers-color-scheme", value: "light" }],
  });
  await viewport(1400);
  await send("Page.navigate", { url: URL_ARG });

  for (let i = 0; i < 40; i++) {
    await sleep(500);
    if ((await ev(`document.querySelectorAll('.js-plotly-plot').length`)) >= 4) break;
  }

  if (TAB_INDEX !== null) {
    await ev(`document.querySelectorAll('div[role="tab"]')[${TAB_INDEX}]?.click()`);
    await sleep(3000);
  }
  await sleep(1500);

  // Size the viewport to the last real element, not the app container:
  // Streamlit gives the container a 100vh minimum, so its bottom would keep
  // growing to match whatever viewport height we set.
  const h = await ev(`(() => {
    const main = document.querySelector('.stMainBlockContainer');
    if (!main) return 1400;
    const kids = [...main.children].filter(el => el.getBoundingClientRect().height > 0);
    const last = kids[kids.length - 1];
    return Math.ceil(last.getBoundingClientRect().bottom + 20);
  })()`);
  await viewport(Math.min(Math.max(h, 600), 4000));
  await sleep(2000);

  const { result } = await send("Page.captureScreenshot", { format: "png" });
  fs.writeFileSync(OUT, Buffer.from(result.data, "base64"));
  console.log("wrote", OUT, fs.statSync(OUT).size, "bytes, height", h);

  ws.close();
  process.exit(0);
})();
