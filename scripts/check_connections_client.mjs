import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const html = readFileSync(new URL("../src/pulseiq/assets/connections/review.html", import.meta.url), "utf8");
const script = html.match(/<script nonce="__NONCE__">([\s\S]*?)<\/script>/)[1];

async function run(mode) {
  const feedback = { textContent: "" };
  const button = { disabled: false, dataset: { source: "source-1", action: "retry" } };
  let click, request, timer, cleared = false;
  const context = vm.createContext({
    document: {
      getElementById: id => id === "config" ? { dataset: { base: "/connections", csrf: "session-token" } } : feedback,
      addEventListener: (_, handler) => { click = handler; },
    },
    AbortController,
    setTimeout: callback => { timer = callback; return 1; },
    clearTimeout: () => { cleared = true; },
    fetch: async (url, options) => {
      request = { url, options };
      assert.equal(button.disabled, true);
      if (mode === "timeout") {
        timer();
        assert.equal(options.signal.aborted, true);
        throw new Error("aborted");
      }
      if (mode === "lost") throw new Error("response lost");
      return { ok: mode === "success" };
    },
  });
  vm.runInContext(script, context);
  await click({ target: { closest: () => button } });
  assert.equal(button.disabled, false);
  assert.equal(cleared, true);
  assert.equal(request.url, "/connections/control");
  assert.equal(request.options.credentials, "same-origin");
  assert.equal(request.options.headers["X-CSRF-Token"], "session-token");
  assert.deepEqual(JSON.parse(request.options.body), { connection_id: "source-1", action: "retry" });
  assert.match(feedback.textContent, mode === "success" ? /Source updated/ : /Reload to check current status/);
  request = null;
  button.disabled = true;
  await click({ target: { closest: () => button } });
  await click({ target: { closest: () => null } });
  assert.equal(request, null);
}

for (const mode of ["success", "rejected", "lost", "timeout"]) await run(mode);
console.log("Connection controls passed: CSRF, success, rejection, response loss, timeout and duplicate press.");
