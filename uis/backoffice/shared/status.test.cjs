"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const element = {
  textContent: "",
  hidden: false,
  className: "",
  attributes: {},
  setAttribute(name, value) { this.attributes[name] = value; },
};
const context = { window: {} };
vm.runInNewContext(fs.readFileSync(`${__dirname}/status.js`, "utf8"), context);
const { setMessage } = context.window.NexovaUIStatus;
setMessage(element, "<b>Seguro</b>", { hiddenWhenEmpty: true });
assert.equal(element.textContent, "<b>Seguro</b>", "message uses textContent, not HTML parsing");
assert.equal(element.hidden, false);
setMessage(element, "", { hiddenWhenEmpty: true });
assert.equal(element.hidden, true, "empty status is hidden when requested");
setMessage(element, "No se pudo guardar", {
  kind: "error",
  role: "alert",
  classes: { base: "base", error: "error-style", success: "success-style" },
});
assert.equal(element.attributes.role, "alert");
assert.equal(element.className, "base error-style");
assert.throws(() => setMessage(null, "x"), error => error.name === "TypeError");
console.log("4 shared status component checks passed");
