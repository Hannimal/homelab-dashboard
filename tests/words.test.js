const test = require("node:test");
const assert = require("node:assert/strict");
const { alertTitle, containerAlert, headline, counts, since } = require("../pi/web/words.js");

const ctr = (name, status) => ({ kind: "container", level: "warn", text: `${name} is ${status}` });
const disk = (mount = "/") => ({ kind: "disk", level: "warn", text: `Disk ${mount} at 91%` });
const host = (over) => ({ name: "a", online: true, status: "ok", alerts: [], ...over });

test("container alerts are split into name and state", () => {
  assert.deepEqual(containerAlert(ctr("what is this", "exited")), { name: "what is this", status: "exited" });
  assert.equal(alertTitle(ctr("grafana", "exited")), "grafana: stopped");
  assert.equal(alertTitle(disk()), "Disk almost full");
  assert.equal(alertTitle({ kind: "new", text: "Something else" }), "Something else");
});

test("a tile's headline names the main problem", () => {
  assert.equal(headline(host()), "");
  assert.equal(headline(host({ alerts: [ctr("a", "exited")] })), "1 container stopped");
  assert.equal(headline(host({ alerts: [ctr("a", "exited"), ctr("b", "dead")] })), "2 containers stopped");
  assert.equal(headline(host({ alerts: [ctr("a", "exited"), ctr("b", "restarting")] })), "2 containers need a look");
  assert.equal(headline(host({ alerts: [disk(), disk("/data"), ctr("a", "restarting")] })), "Disk almost full");
  assert.equal(headline(host({ online: false, status: "warn" })), "Not responding");
  assert.equal(headline(host({ online: false, status: "down" })), "Offline");
  assert.equal(headline(host({ online: false, status: "paused", paused: true })), "Paused");
});

test("the overview counts every server once, by state", () => {
  const ok = host(), warn = host({ status: "warn" }), down = host({ status: "down" }), paused = host({ status: "paused", paused: true });
  const text = (hosts) => counts(hosts).map((c) => c.text).join(", ");
  assert.equal(text([ok, ok]), "2 healthy");
  assert.equal(text([ok, warn]), "1 healthy, 1 needs attention");
  assert.equal(text([paused, down, warn, ok, warn]), "1 healthy, 2 need attention, 1 offline, 1 paused");
  assert.deepEqual(counts([down]), [{ level: "down", text: "1 offline" }]);
  assert.deepEqual(counts([]), []);
});

test("since shows a time today and a date after a day", () => {
  const at = new Date(2026, 11, 26, 14, 2).getTime();
  assert.equal(since(at, at + 3600e3), "since 14:02");
  assert.equal(since(at, at + 90000e3), "since 26 Dec");
  assert.equal(since(undefined, at), "");
});
