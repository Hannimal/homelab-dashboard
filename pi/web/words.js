// Turns alerts and container states into the short, plain wording shown on the screen.
// Pure functions with no DOM access, so tests/words.test.js can run them in Node.
(function (root) {
  const TITLES = { cpu: "CPU very busy", mem: "Memory almost full", disk: "Disk almost full", temp: "Running hot", down: "Offline",
                   volume: "Volume problem", raid: "RAID problem", drive: "Disk problem", drivetemp: "Disk running hot",
                   fan: "Fan stopped" };
  const CONTAINER = { running: "Running", exited: "Stopped", dead: "Stopped", restarting: "Restarting", unhealthy: "Unhealthy",
                      paused: "Paused", created: "Not started" };

  const containerStatus = (status) => CONTAINER[status] || status;
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

  // A container alert reads "<name> is <status>"
  function containerAlert(alert) {
    const cut = alert.text.lastIndexOf(" is ");
    return { name: alert.text.slice(0, cut), status: alert.text.slice(cut + 4) };
  }

  function alertTitle(alert) {
    if (alert.kind !== "container") return TITLES[alert.kind] || alert.text;
    const c = containerAlert(alert);
    return `${c.name}: ${containerStatus(c.status).toLowerCase()}`;
  }

  // The one line on a server's tile, "" when there is nothing to say
  function headline(host) {
    if (host.paused) return "Paused";
    if (host.status === "down") return "Offline";
    if (!host.online) return "Not responding";
    const parts = [...new Set(host.alerts.filter((a) => a.kind !== "container").map(alertTitle))];
    const bad = host.alerts.filter((a) => a.kind === "container").map((a) => containerStatus(containerAlert(a).status));
    if (bad.length) {
      const same = bad.every((s) => s === bad[0]);
      parts.push(same ? `${plural(bad.length, "container")} ${bad[0].toLowerCase()}` : `${bad.length} containers need a look`);
    }
    return parts[0] || "";   // the number of problems is shown next to it
  }

  // The line at the top of the overview: one count per state that occurs, every server counted once
  function counts(hosts) {
    const n = (test) => hosts.filter(test).length;
    const warn = n((h) => !h.paused && h.status !== "ok" && h.status !== "down");
    return [
      { level: "ok", n: n((h) => !h.paused && h.status === "ok"), text: "healthy" },
      { level: "warn", n: warn, text: warn === 1 ? "needs attention" : "need attention" },
      { level: "down", n: n((h) => !h.paused && h.status === "down"), text: "offline" },
      { level: "paused", n: n((h) => h.paused), text: "paused" },
    ].filter((c) => c.n).map((c) => ({ level: c.level, text: `${c.n} ${c.text}` }));
  }

  // "since 14:02", or "since 26 Dec" once it is more than a day ago. Times are in milliseconds.
  function since(ms, nowMs) {
    if (!ms) return "";
    const d = new Date(ms), two = (n) => String(n).padStart(2, "0");
    if (nowMs - ms < 86400000) return `since ${two(d.getHours())}:${two(d.getMinutes())}`;
    return `since ${d.getDate()} ${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][d.getMonth()]}`;
  }

  const api = { containerStatus, containerAlert, alertTitle, headline, counts, since };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.HomelabWords = api;
})(this);
