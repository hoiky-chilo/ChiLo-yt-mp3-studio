const BACKEND_BASE = "http://127.0.0.1:8788";

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || !msg.type) return false;

  if (msg.type === "BACKEND_FETCH") {
    const url = BACKEND_BASE + msg.path;
    const opts = {
      method: msg.method || "GET",
      headers: { "Content-Type": "application/json" },
    };
    if (msg.body !== undefined) {
      opts.body = typeof msg.body === "string" ? msg.body : JSON.stringify(msg.body);
    }
    fetch(url, opts)
      .then(async (res) => {
        const data = await res.json().catch(() => ({ ok: false, error: `HTTP ${res.status}` }));
        sendResponse(data);
      })
      .catch((err) => {
        sendResponse({
          ok: false,
          offline: true,
          error: "連唔到本機背景服務 (127.0.0.1:8788)，請先雙擊執行 start-backend.bat",
          detail: String(err),
        });
      });
    return true;
  }

  if (msg.type === "OPEN_SIDEPANEL") {
    const tabId = msg.tabId || (sender.tab && sender.tab.id);
    const windowId = msg.windowId || (sender.tab && sender.tab.windowId);
    if (tabId) {
      chrome.sidePanel
        .open({ tabId })
        .then(() => sendResponse({ ok: true }))
        .catch((err) => {
          if (windowId) {
            chrome.sidePanel
              .open({ windowId })
              .then(() => sendResponse({ ok: true }))
              .catch((e2) => sendResponse({ ok: false, error: String(e2) }));
          } else {
            sendResponse({ ok: false, error: String(err) });
          }
        });
      return true;
    }
  }

  return false;
});
