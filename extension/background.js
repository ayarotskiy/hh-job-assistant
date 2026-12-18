// job-search: по заданиям сервера снимает страницы hh.ru и отдаёт сырой HTML.
// Окон и вкладок не создаёт. Service worker MV3 засыпает через ~30 с простоя,
// поэтому задания идут по одному: следующее ставится отдельным alarm.
const DEFAULT_URL = "https://jobs.example.com";

chrome.runtime.onInstalled.addListener(() => chrome.alarms.create("poll", { periodInMinutes: 30 }));
chrome.runtime.onStartup.addListener(() => {
  chrome.alarms.create("poll", { periodInMinutes: 30 });
  step();
});
chrome.alarms.onAlarm.addListener((a) => {
  if (a.name === "poll" || a.name === "next") step();
});
chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  if (msg && msg.type === "run") {
    // «Снять сейчас»: полчаса задания идут и вне дневного окна сервера.
    chrome.storage.local.set({ manualUntil: Date.now() + 30 * 60 * 1000 }).then(step).then(() => reply({ ok: true }));
    return true;
  }
  return false;
});

async function cfg() {
  const c = await chrome.storage.local.get(["url", "user", "token"]);
  return { url: (c.url || DEFAULT_URL).replace(/\/+$/, ""), user: c.user || "js-ext", token: c.token || "" };
}

// Токен портала на пути api — HTTP Basic: имя токена и сам токен.
async function api(c, method, path, body) {
  const r = await fetch(c.url + path, {
    method,
    headers: { "Content-Type": "application/json",
               "Authorization": "Basic " + btoa(unescape(encodeURIComponent(c.user + ":" + c.token))) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(`job-search ${r.status}: ${j.error || ""}`);
  return j;
}

async function log(msg, err) {
  await chrome.storage.local.set({ last: { msg, err: !!err, at: new Date().toISOString() } });
}

function blockKind(url) {
  if (url.includes("/account/captcha")) return "captcha";
  if (url.includes("/account/login")) return "login";
  return null;
}

async function step() {
  const c = await cfg();
  if (!c.token) return log("не задан токен", true);
  let task;
  try {
    const { manualUntil } = await chrome.storage.local.get("manualUntil");
    const r = await api(c, "GET", "/api/next" + ((manualUntil || 0) > Date.now() ? "?manual=1" : ""));
    if (r.stop) return log("стоп: " + (r.reason || "hh остановлен"), true);
    task = r.task;
  } catch (e) {
    return log(String(e.message || e), true);
  }
  if (!task) return log("заданий нет: поиск по расписанию 8:00–22:00 (Новосибирск), раз в 7 часов");
  let resp, html;
  try {
    resp = await fetch(task.url, { credentials: "include", redirect: "follow" });
    html = await resp.text();
  } catch (e) {
    await api(c, "POST", "/api/block", { reason: "network", url: task.url, error: String(e.message || e) }).catch(() => {});
    return log("сеть: " + (e.message || e), true);
  }
  try {
    const kind = blockKind(resp.url);
    if (kind) {
      await api(c, "POST", "/api/block", { reason: kind, url: task.url, final_url: resp.url });
      return log(kind === "captcha" ? "капча на hh" : "нужно войти в hh", true);
    }
    const r = await api(c, "POST", "/api/snapshot",
      { kind: task.kind, url: task.url, final_url: resp.url, http_status: resp.status, html });
    if (r.stop) return log("стоп: " + r.result, true);
    await log(`${task.kind}: ${r.result}${r.error ? " — " + r.error : ""}, записей ${r.items}`, r.result !== "ok");
    chrome.alarms.create("next", { delayInMinutes: 0.5 + Math.random() * 1.5 });
  } catch (e) {
    await log(String(e.message || e), true);
  }
}
