// Turns alerts and container states into the short, plain wording shown on the screen.
// Pure functions with no DOM access, so tests/words.test.js can run them in Node.
(function (root) {
  const TITLES = { cpu: "CPU very busy", mem: "Memory almost full", disk: "Disk almost full", temp: "Running hot", down: "Offline" };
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
    return parts.length > 1 ? `${parts[0]} +${parts.length - 1}` : parts[0] || "";
  }

  // The sentence at the top of the home screen
  function summary(hosts) {
    const active = hosts.filter((h) => !h.paused), bad = active.filter((h) => h.status !== "ok");
    const paused = hosts.length - active.length, extra = paused ? ` · ${paused} paused` : "";
    if (!active.length) return { level: "", text: "All servers are paused" };
    if (bad.length) {
      const text = active.length === 1 ? "Your server needs attention" : `${bad.length} of ${active.length} servers need${bad.length === 1 ? "s" : ""} attention`;
      return { level: bad.some((h) => h.status === "down") ? "down" : "warn", text: text + extra };
    }
    return { level: "ok", text: (active.length === 1 ? "Your server is fine" : `All ${active.length} servers are fine`) + extra };
  }

  // "since 14:02", or "since 26 Dec" once it is more than a day ago. Times are in milliseconds.
  function since(ms, nowMs) {
    if (!ms) return "";
    const d = new Date(ms), two = (n) => String(n).padStart(2, "0");
    if (nowMs - ms < 86400000) return `since ${two(d.getHours())}:${two(d.getMinutes())}`;
    return `since ${d.getDate()} ${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][d.getMonth()]}`;
  }

  const api = { containerStatus, containerAlert, alertTitle, headline, summary, since };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.HomelabWords = api;
})(this);
