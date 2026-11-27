const BACKEND = "http://127.0.0.1:8788";
const I18N = window.YTMP3_I18N;

const btnLang = document.getElementById("btnLang");
const elBadge = document.getElementById("backendBadge");
const elOffline = document.getElementById("offlineNotice");
const elUrl = document.getElementById("urlInput");
const elTabTitle = document.getElementById("tabTitle");
const elOutputDir = document.getElementById("outputDir");
const elQuality = document.getElementById("qualitySelect");
const elSplitMode = document.getElementById("splitModeSelect");
const btnPickDir = document.getElementById("btnPickDir");
const btnOpenDir = document.getElementById("btnOpenDir");
const btnOneClick = document.getElementById("btnOneClick");
const btnOpenSidePanel = document.getElementById("btnOpenSidePanel");
const elProgWrap = document.getElementById("progressWrap");
const elProgFill = document.getElementById("progressFill");
const elStatusMsg = document.getElementById("statusMsg");

let currentTab = null;
let lastActualDir = null;
let pollTimer = null;
let isOnline = false;

async function api(path, method = "GET", body = undefined) {
  try {
    const opts = { method, headers: { "Content-Type": "application/json" } };
    if (body !== undefined) opts.body = JSON.stringify(body);
    const res = await fetch(BACKEND + path, opts);
    return await res.json();
  } catch (err) {
    return { ok: false, offline: true, error: String(err) };
  }
}

function renderLangUI() {
  I18N.applyDom(document);
  btnLang.textContent = I18N.t("toggle_btn");
  elBadge.textContent = isOnline ? I18N.t("ready_badge") : I18N.t("offline_badge");
}

btnLang.addEventListener("click", async () => {
  await I18N.toggleLang();
  renderLangUI();
});

async function init() {
  await I18N.initLang();
  I18N.applyDom(document);
  btnLang.textContent = I18N.t("toggle_btn");

  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  currentTab = tab || null;
  if (tab && tab.url && (tab.url.includes("youtube.com/watch") || tab.url.includes("youtube.com/live/") || tab.url.includes("youtu.be/"))) {
    elUrl.value = tab.url;
    elTabTitle.textContent = tab.title ? `📺 ${tab.title.replace(/\s*-\s*YouTube$/i, "")}` : "";
  }

  const st = await api("/api/status");
  if (!st.ok) {
    isOnline = false;
    elBadge.className = "badge badge-err";
    elBadge.textContent = I18N.t("offline_badge");
    elOffline.style.display = "block";
    btnOneClick.disabled = true;
    return;
  }

  isOnline = true;
  elBadge.className = "badge badge-ok";
  elBadge.textContent = I18N.t("ready_badge");
  elOffline.style.display = "none";

  const s = st.settings || {};
  elOutputDir.value = s.output_dir || "";
  elQuality.value = s.quality || "320k";
  elSplitMode.value = s.split_mode || "auto";

  if (elUrl.value) {
    const vstate = await api(`/api/video?url=${encodeURIComponent(elUrl.value)}`);
    if (vstate.ok && vstate.active_job) {
      startPolling(vstate.active_job.job_id);
    } else if (vstate.ok && vstate.cached && vstate.state) {
      lastActualDir = vstate.state.actual_output_dir;
      elProgWrap.classList.add("active");
      elProgFill.style.width = "100%";
      elStatusMsg.textContent = I18N.t("cached_hint", { n: vstate.state.exported_files?.length || 0 });
    }
  }
}

async function persistSettings() {
  await api("/api/settings", "POST", {
    output_dir: elOutputDir.value.trim(),
    quality: elQuality.value,
    split_mode: elSplitMode.value,
  });
}

elQuality.addEventListener("change", persistSettings);
elSplitMode.addEventListener("change", persistSettings);
elOutputDir.addEventListener("change", persistSettings);

btnPickDir.addEventListener("click", async () => {
  btnPickDir.disabled = true;
  const res = await api("/api/pick-folder", "POST", {});
  btnPickDir.disabled = false;
  if (res.ok && !res.cancelled && res.output_dir) {
    elOutputDir.value = res.output_dir;
  } else if (!res.ok && res.error) {
    alert(res.error);
  }
});

btnOpenDir.addEventListener("click", async () => {
  await api("/api/open-folder", "POST", { path: lastActualDir || elOutputDir.value.trim() });
});

btnOneClick.addEventListener("click", async () => {
  const url = elUrl.value.trim();
  if (!url) {
    alert(I18N.t("need_url_alert"));
    return;
  }
  btnOneClick.disabled = true;
  elProgWrap.classList.add("active");
  elProgFill.style.width = "4%";
  elStatusMsg.textContent = I18N.t("starting_job");

  const res = await api("/api/one-click", "POST", {
    url,
    output_dir: elOutputDir.value.trim(),
    quality: elQuality.value,
    split_mode: elSplitMode.value,
  });

  if (!res.ok) {
    btnOneClick.disabled = false;
    elStatusMsg.textContent = `❌ ${res.error}`;
    return;
  }
  startPolling(res.job_id);
});

function startPolling(jobId) {
  if (pollTimer) clearInterval(pollTimer);
  btnOneClick.disabled = true;
  elProgWrap.classList.add("active");

  pollTimer = setInterval(async () => {
    const res = await api(`/api/jobs/${jobId}`);
    if (!res.ok || !res.job) return;
    const j = res.job;
    elProgFill.style.width = `${Math.max(5, j.progress || 0)}%`;
    elStatusMsg.textContent = j.message || "";

    if (j.status === "done") {
      clearInterval(pollTimer);
      btnOneClick.disabled = false;
      elProgFill.style.width = "100%";
      lastActualDir = j.result?.actual_output_dir || null;
      elStatusMsg.textContent = `✅ ${j.message}`;
    } else if (j.status === "error") {
      clearInterval(pollTimer);
      btnOneClick.disabled = false;
      elStatusMsg.textContent = `❌ ${j.error || j.message}`;
    }
  }, 700);
}

btnOpenSidePanel.addEventListener("click", async () => {
  if (currentTab && currentTab.id) {
    chrome.runtime.sendMessage({ type: "OPEN_SIDEPANEL", tabId: currentTab.id, windowId: currentTab.windowId }, () => {
      window.close();
    });
  }
});

init();
