const test = require("node:test");
const assert = require("node:assert/strict");
const { alertTitle, containerAlert, headline, summary, since } = require("../pi/web/words.js");

const ctr = (name, status) => ({ kind: "container", level: "warn", text: `${name} is ${status}` });
const disk = (mount = "/") => ({ kind: "disk", level: "warn", text: `Disk ${mount} at 91%` });
const host = (over) => ({ name: "a", online: true, status: "ok", alerts: [], ...over });

test("container alerts are split into name and state", () => {
  assert.deepEqual(containerAlert(ctr("what is this", "exited")), { name: "what is this", status: "exited" });
  assert.equal(alertTitle(ctr("grafana", "exited")), "grafana: stopped");
  assert.equal(alertTitle(disk()), "Disk almost full");
  assert.equal(alertTitle({ kind: "new", text: "Something else" }), "Something else");
});

test("a tile's headline names the main problem and counts the rest", () => {
  assert.equal(headline(host()), "");
  assert.equal(headline(host({ alerts: [ctr("a", "exited")] })), "1 container stopped");
  assert.equal(headline(host({ alerts: [ctr("a", "exited"), ctr("b", "dead")] })), "2 containers stopped");
  assert.equal(headline(host({ alerts: [ctr("a", "exited"), ctr("b", "restarting")] })), "2 containers need a look");
  assert.equal(headline(host({ alerts: [disk(), disk("/data"), ctr("a", "restarting")] })), "Disk almost full +1");
  assert.equal(headline(host({ online: false, status: "warn" })), "Not responding");
  assert.equal(headline(host({ online: false, status: "down" })), "Offline");
  assert.equal(headline(host({ online: false, status: "paused", paused: true })), "Paused");
});

test("the summary leaves paused servers out", () => {
  const ok = host(), warn = host({ status: "warn" }), down = host({ status: "down" }), paused = host({ status: "paused", paused: true });
  assert.deepEqual(summary([ok, ok]), { level: "ok", text: "All 2 servers are fine" });
  assert.deepEqual(summary([ok, warn, paused]), { level: "warn", text: "1 of 2 servers needs attention · 1 paused" });
  assert.equal(summary([ok, warn, down]).level, "down");
  assert.equal(summary([ok]).text, "Your server is fine");
  assert.equal(summary([paused]).text, "All servers are paused");
});

test("since shows a time today and a date after a day", () => {
  const at = new Date(2026, 11, 26, 14, 2).getTime();
  assert.equal(since(at, at + 3600e3), "since 14:02");
  assert.equal(since(at, at + 90000e3), "since 26 Dec");
  assert.equal(since(undefined, at), "");
});
