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
const plActionRow = document.getElementById("plActionRow");
const btnPlFull = document.getElementById("btnPlFull");
const btnPlPreview = document.getElementById("btnPlPreview");
const plPickerCard = document.getElementById("plPickerCard");
const plHeadTitle = document.getElementById("plHeadTitle");
const plSubMeta = document.getElementById("plSubMeta");
const plList = document.getElementById("plList");
const btnPlToggleAll = document.getElementById("btnPlToggleAll");
const btnPlDownloadSel = document.getElementById("btnPlDownloadSel");
const btnOpenSidePanel = document.getElementById("btnOpenSidePanel");
const elProgWrap = document.getElementById("progressWrap");
const elProgFill = document.getElementById("progressFill");
const elStatusMsg = document.getElementById("statusMsg");

let currentTab = null;
let lastActualDir = null;
let pollTimer = null;
let isOnline = false;
let currentPlaylist = null;

function parseUrlKind(raw) {
  const mUrl = String(raw || "").match(/https?:\/\/[^\s<>"']+/);
  const clean = mUrl ? mUrl[0] : String(raw || "").trim();
  if (!clean) return { valid: false, isPurePlaylist: false, hasUserPlaylist: false, videoId: null, playlistId: null };
  try {
    const u = new URL(clean);
    const host = u.hostname.toLowerCase();
    if (!host.includes("youtube.com") && !host.includes("youtu.be")) {
      return { valid: false, isPurePlaylist: false, hasUserPlaylist: false, videoId: null, playlistId: null };
    }
    let vid = null;
    if (host.includes("youtu.be")) {
      const seg = u.pathname.replace(/^\/+/, "").split("/")[0];
      if (/^[A-Za-z0-9_-]{11}$/.test(seg)) vid = seg;
    } else {
      const qv = u.searchParams.get("v");
      if (qv && /^[A-Za-z0-9_-]{11}$/.test(qv)) vid = qv;
      else {
        const parts = u.pathname.split("/").filter(Boolean);
        if (parts.length >= 2 && ["shorts", "live", "embed", "v"].includes(parts[0]) && /^[A-Za-z0-9_-]{11}$/.test(parts[1])) {
          vid = parts[1];
        }
      }
    }
    const list = u.searchParams.get("list");
    const pid = list && /^[A-Za-z0-9_-]{2,128}$/.test(list) ? list : null;
    const isMix = !pid || ["WL", "LL", "LM"].includes(pid) || (pid.startsWith("RD") && !pid.startsWith("RDCLAK"));
    return {
      valid: Boolean(vid || pid),
      videoId: vid,
      playlistId: pid,
      isPurePlaylist: Boolean(pid && !vid),
      hasUserPlaylist: Boolean(pid && !isMix),
    };
  } catch {
    return { valid: false, isPurePlaylist: false, hasUserPlaylist: false, videoId: null, playlistId: null };
  }
}

function fmtDur(sec) {
  sec = Math.max(0, Math.round(Number(sec) || 0));
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function updatePopupUrlMode(resetPicker = false) {
  if (resetPicker) {
    currentPlaylist = null;
    plPickerCard.style.display = "none";
  }
  const info = parseUrlKind(elUrl.value);
  if (info.isPurePlaylist) {
    btnOneClick.textContent = I18N.t("one_click_pl_btn");
    plActionRow.style.display = "flex";
    btnPlFull.style.display = "none";
  } else if (info.hasUserPlaylist && info.videoId) {
    btnOneClick.textContent = I18N.t("one_click_single_in_pl");
    plActionRow.style.display = "flex";
    btnPlFull.style.display = "inline-flex";
  } else {
    btnOneClick.textContent = I18N.t("one_click_btn");
    plActionRow.style.display = "none";
  }
  if (currentPlaylist) renderPlaylistPicker();
}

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
  updatePopupUrlMode(false);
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
  if (tab && tab.url) {
    const parsedTab = parseUrlKind(tab.url);
    if (parsedTab.valid) {
      elUrl.value = tab.url;
      const icon = parsedTab.isPurePlaylist ? "📚" : "📺";
      elTabTitle.textContent = tab.title ? `${icon} ${tab.title.replace(/\s*-\s*YouTube(?:\s*Music)?$/i, "")}` : "";
    }
  }
  updatePopupUrlMode(true);

  const st = await api("/api/status");
  if (!st.ok) {
    isOnline = false;
    elBadge.className = "badge badge-err";
    elBadge.textContent = I18N.t("offline_badge");
    elOffline.style.display = "block";
    btnOneClick.disabled = true;
    btnPlFull.disabled = true;
    btnPlPreview.disabled = true;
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
    const info = parseUrlKind(elUrl.value);
    if (info.hasUserPlaylist) {
      const pstate = await api(`/api/playlist?url=${encodeURIComponent(elUrl.value)}&active_only=1`);
      if (pstate.ok && pstate.active_job) {
        startPolling(pstate.active_job.job_id);
        return;
      }
    }
    if (info.videoId) {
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
elUrl.addEventListener("input", () => updatePopupUrlMode(true));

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

async function launchJob(extraPayload = {}) {
  const url = elUrl.value.trim();
  if (!url) {
    alert(I18N.t("need_url_alert"));
    return;
  }
  setJobButtonsDisabled(true);
  elProgWrap.classList.add("active");
  elProgFill.style.width = "4%";
  elStatusMsg.textContent = I18N.t("starting_job");

  const res = await api("/api/one-click", "POST", {
    url,
    output_dir: elOutputDir.value.trim(),
    quality: elQuality.value,
    split_mode: elSplitMode.value,
    ...extraPayload,
  });

  if (!res.ok) {
    setJobButtonsDisabled(false);
    elStatusMsg.textContent = `❌ ${res.error}`;
    return;
  }
  startPolling(res.job_id);
}

function setJobButtonsDisabled(disabled) {
  btnOneClick.disabled = disabled;
  btnPlFull.disabled = disabled;
  if (currentPlaylist) {
    const selCount = currentPlaylist.items.filter((it) => it.available && it.selected !== false).length;
    btnPlDownloadSel.disabled = disabled || selCount === 0;
  } else {
    btnPlDownloadSel.disabled = disabled;
  }
}

btnOneClick.addEventListener("click", () => {
  const info = parseUrlKind(elUrl.value);
  launchJob(info.isPurePlaylist ? { playlist_mode: true } : { playlist_mode: false });
});

btnPlFull.addEventListener("click", () => {
  launchJob({ playlist_mode: true });
});

function updatePlSelBtnLabel() {
  if (!currentPlaylist) return;
  const selCount = currentPlaylist.items.filter((it) => it.available && it.selected !== false).length;
  btnPlDownloadSel.textContent = I18N.t("pl_dl_sel", { n: selCount });
  btnPlDownloadSel.disabled = selCount === 0;
}

function renderPlaylistPicker() {
  if (!currentPlaylist) return;
  plPickerCard.style.display = "block";
  plHeadTitle.textContent = `📚 ${currentPlaylist.title || "Playlist"}`;
  plHeadTitle.title = currentPlaylist.title || "";
  let metaStr = I18N.t("pl_meta", { n: currentPlaylist.available_count || 0 });
  if (currentPlaylist.unavailable_count > 0) {
    metaStr += I18N.t("pl_unavail_note", { u: currentPlaylist.unavailable_count });
  }
  if (currentPlaylist.truncated) {
    metaStr += I18N.t("pl_trunc_note", { m: currentPlaylist.max_items || 100 });
  }
  plSubMeta.textContent = metaStr;

  plList.innerHTML = "";
  currentPlaylist.items.forEach((it) => {
    const row = document.createElement("label");
    row.className = "pl-item" + (it.available ? "" : " unavail");
    const chk = document.createElement("input");
    chk.type = "checkbox";
    chk.disabled = !it.available;
    chk.checked = Boolean(it.available && it.selected !== false);
    chk.addEventListener("change", () => {
      it.selected = chk.checked;
      updatePlSelBtnLabel();
    });

    const num = document.createElement("span");
    num.className = "pl-item-num";
    num.textContent = "#" + String(it.index).padStart(2, "0");

    const title = document.createElement("span");
    title.className = "pl-item-title";
    const disp = it.available
      ? (it.artist ? `${it.artist} - ${it.title}` : it.title)
      : `${I18N.t("pl_unavail_tag")} ${it.raw_title || ""}`;
    title.textContent = disp;
    title.title = disp;

    const dur = document.createElement("span");
    dur.className = "pl-item-dur";
    dur.textContent = it.duration > 0 ? fmtDur(it.duration) : "";

    row.appendChild(chk);
    row.appendChild(num);
    row.appendChild(title);
    row.appendChild(dur);
    plList.appendChild(row);
  });
  updatePlSelBtnLabel();
}

btnPlPreview.addEventListener("click", async () => {
  const url = elUrl.value.trim();
  if (!url) {
    alert(I18N.t("need_url_alert"));
    return;
  }
  btnPlPreview.disabled = true;
  btnPlPreview.textContent = I18N.t("pl_loading");
  const res = await api(`/api/playlist?url=${encodeURIComponent(url)}`);
  btnPlPreview.disabled = false;
  btnPlPreview.textContent = I18N.t("pl_prev_btn");
  if (!res.ok) {
    elProgWrap.classList.add("active");
    elStatusMsg.textContent = `❌ ${res.error}`;
    return;
  }
  currentPlaylist = res.playlist;
  currentPlaylist.items.forEach((it) => {
    it.selected = Boolean(it.available);
  });
  renderPlaylistPicker();
});

btnPlToggleAll.addEventListener("click", () => {
  if (!currentPlaylist) return;
  const avail = currentPlaylist.items.filter((it) => it.available);
  const allOn = avail.every((it) => it.selected !== false);
  avail.forEach((it) => {
    it.selected = !allOn;
  });
  renderPlaylistPicker();
});

btnPlDownloadSel.addEventListener("click", () => {
  if (!currentPlaylist) return;
  const ids = currentPlaylist.items
    .filter((it) => it.available && it.selected !== false)
    .map((it) => it.video_id);
  if (!ids.length) return;
  launchJob({ playlist_mode: true, selected_video_ids: ids });
});

function startPolling(jobId) {
  if (pollTimer) clearInterval(pollTimer);
  setJobButtonsDisabled(true);
  elProgWrap.classList.add("active");

  pollTimer = setInterval(async () => {
    const res = await api(`/api/jobs/${jobId}`);
    if (!res.ok || !res.job) return;
    const j = res.job;
    elProgFill.style.width = `${Math.max(5, j.progress || 0)}%`;
    elStatusMsg.textContent = j.message || "";

    if (j.status === "done") {
      clearInterval(pollTimer);
      setJobButtonsDisabled(false);
      elProgFill.style.width = "100%";
      lastActualDir = j.result?.actual_output_dir || null;
      elStatusMsg.textContent = `✅ ${j.message}`;
    } else if (j.status === "error") {
      clearInterval(pollTimer);
      setJobButtonsDisabled(false);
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
