const $ = (id) => document.getElementById(id);

async function show() {
  const c = await chrome.storage.local.get(["url", "user", "token", "last"]);
  $("url").value = c.url || "";
  $("user").value = c.user || "";
  $("token").value = c.token || "";
  const l = c.last;
  $("last").className = l && l.err ? "err" : "";
  $("last").textContent = l ? `${new Date(l.at).toLocaleString("ru-RU")}: ${l.msg}` : "прогонов ещё не было";
}

$("save").onclick = async () => {
  await chrome.storage.local.set({ url: $("url").value.trim(), user: $("user").value.trim(), token: $("token").value.trim() });
  show();
};
$("run").onclick = async () => {
  $("last").textContent = "идёт…";
  await chrome.runtime.sendMessage({ type: "run" });
  show();
};
show();
