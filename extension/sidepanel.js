const BACKEND = "http://127.0.0.1:8788";
const I18N = window.YTMP3_I18N;

const btnLang = document.getElementById("btnLang");
const spBadge = document.getElementById("spBadge");
const cachedSelect = document.getElementById("cachedSelect");
const btnSyncTab = document.getElementById("btnSyncTab");
const btnClearCache = document.getElementById("btnClearCache");
const chkRequireVocals = document.getElementById("chkRequireVocals");
const videoHero = document.getElementById("videoHero");
const heroThumb = document.getElementById("heroThumb");
const heroTitle = document.getElementById("heroTitle");
const heroSub = document.getElementById("heroSub");
const notCachedBox = document.getElementById("notCachedBox");
const btnInitialDownload = document.getElementById("btnInitialDownload");
const spProgressWrap = document.getElementById("spProgressWrap");
const spProgressFill = document.getElementById("spProgressFill");
const spStatusMsg = document.getElementById("spStatusMsg");

const workspace = document.getElementById("workspace");
const strategyTag = document.getElementById("strategyTag");
const canvas = document.getElementById("timelineCanvas");
const ctx = canvas.getContext("2d");

const slMinSong = document.getElementById("slMinSong");
const slSpeech = document.getElementById("slSpeech");
const slMusic = document.getElementById("slMusic");
const slMerge = document.getElementById("slMerge");
const slPadStart = document.getElementById("slPadStart");
const slPadEnd = document.getElementById("slPadEnd");

const valMinSong = document.getElementById("valMinSong");
const valSpeech = document.getElementById("valSpeech");
const valMusic = document.getElementById("valMusic");
const valMerge = document.getElementById("valMerge");
const valPadStart = document.getElementById("valPadStart");
const valPadEnd = document.getElementById("valPadEnd");

const btnRecomputeAI = document.getElementById("btnRecomputeAI");
const btnScanOCR = document.getElementById("btnScanOCR");
const btnUseChapters = document.getElementById("btnUseChapters");
const btnUseSingle = document.getElementById("btnUseSingle");
const customTsText = document.getElementById("customTsText");
const btnGrabSelection = document.getElementById("btnGrabSelection");
const btnParseTs = document.getElementById("btnParseTs");

const metaArtist = document.getElementById("metaArtist");
const metaAlbum = document.getElementById("metaAlbum");
const metaYear = document.getElementById("metaYear");
const spOutputDir = document.getElementById("spOutputDir");
const spBtnPickDir = document.getElementById("spBtnPickDir");
const spBtnOpenDir = document.getElementById("spBtnOpenDir");
const spQuality = document.getElementById("spQuality");
const chkSubfolder = document.getElementById("chkSubfolder");
const chkFade = document.getElementById("chkFade");

const segHeadText = document.getElementById("segHeadText");
const trackListEl = document.getElementById("trackList");
const btnAddSeg = document.getElementById("btnAddSeg");
const btnCheckAll = document.getElementById("btnCheckAll");
const btnReexport = document.getElementById("btnReexport");
const btnOpenActualDir = document.getElementById("btnOpenActualDir");
const btnDownloadZip = document.getElementById("btnDownloadZip");
const reexportMsg = document.getElementById("reexportMsg");

let currentVideoId = null;
let currentUrl = null;
let currentState = null;
let activePoll = null;
let lastCacheMb = 0;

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

function fmtTime(sec) {
  sec = Math.max(0, Number(sec) || 0);
  const whole = Math.floor(sec);
  const tenths = Math.round((sec - whole) * 10) % 10;
  const h = Math.floor(whole / 3600);
  const m = Math.floor((whole % 3600) / 60);
  const s = whole % 60;
  const pad2 = (n) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${pad2(m)}:${pad2(s)}.${tenths}` : `${pad2(m)}:${pad2(s)}.${tenths}`;
}

function parseTimeStr(str) {
  const s = String(str || "").trim();
  if (/^\d+(\.\d+)?$/.test(s)) return Number(s);
  const parts = s.split(":").map((p) => Number(p));
  if (parts.some((n) => isNaN(n))) return 0;
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  if (parts.length === 2) return parts[0] * 60 + parts[1];
  return 0;
}

async function getActiveYtTab() {
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  return tabs[0] || null;
}

async function sendToActiveTab(msg) {
  const tab = await getActiveYtTab();
  if (!tab || !tab.id) return null;
  return new Promise((resolve) => {
    chrome.tabs.sendMessage(tab.id, msg, (resp) => {
      if (chrome.runtime.lastError) resolve(null);
      else resolve(resp);
    });
  });
}

function applyAllLang() {
  I18N.applyDom(document);
  btnLang.textContent = I18N.t("toggle_btn");
  if (spBadge.classList.contains("badge-ok")) {
    spBadge.textContent = I18N.t("ready_sp", { mb: lastCacheMb });
  } else {
    spBadge.textContent = I18N.t("offline_badge");
  }
  const firstOpt = cachedSelect.querySelector('option[value=""]');
  if (firstOpt) firstOpt.textContent = I18N.t("sp_follow_tab");
  if (currentState) renderTrackList();
}

btnLang.addEventListener("click", async () => {
  await I18N.toggleLang();
  applyAllLang();
});

function bindSliderLabels() {
  const pairs = [
    [slMinSong, valMinSong, "s"],
    [slSpeech, valSpeech, ""],
    [slMusic, valMusic, ""],
    [slMerge, valMerge, "s"],
    [slPadStart, valPadStart, "s"],
    [slPadEnd, valPadEnd, "s"],
  ];
  for (const [sl, lbl, unit] of pairs) {
    sl.addEventListener("input", () => {
      lbl.textContent = `${sl.value}${unit}`;
    });
  }
}

async function refreshBackendStatus() {
  const st = await api("/api/status");
  if (!st.ok) {
    spBadge.className = "badge badge-err";
    spBadge.textContent = I18N.t("offline_badge");
    return null;
  }
  lastCacheMb = st.cache_size_mb || 0;
  spBadge.className = "badge badge-ok";
  spBadge.textContent = I18N.t("ready_sp", { mb: lastCacheMb });

  const curVal = cachedSelect.value;
  cachedSelect.innerHTML = `<option value="">${I18N.t("sp_follow_tab")}</option>`;
  for (const item of st.cached_videos || []) {
    const opt = document.createElement("option");
    opt.value = item.video_id;
    opt.textContent = `📦 ${item.title} (${item.exported_count})`;
    cachedSelect.appendChild(opt);
  }
  if (curVal) cachedSelect.value = curVal;
  return st;
}

async function syncWithCurrentSelection() {
  const st = await refreshBackendStatus();
  if (!st) return;

  if (cachedSelect.value) {
    await loadVideoByIdOrUrl(cachedSelect.value, null);
    return;
  }

  const tab = await getActiveYtTab();
  if (tab && tab.url && (tab.url.includes("youtube.com/watch") || tab.url.includes("youtube.com/live/") || tab.url.includes("youtu.be/"))) {
    currentUrl = tab.url;
    await loadVideoByIdOrUrl(tab.url, tab.title || "");
  } else if ((st.cached_videos || []).length > 0) {
    cachedSelect.value = st.cached_videos[0].video_id;
    await loadVideoByIdOrUrl(st.cached_videos[0].video_id, null);
  }
}

async function loadVideoByIdOrUrl(idOrUrl, fallbackTitle) {
  const res = await api(`/api/video?url=${encodeURIComponent(idOrUrl)}`);
  if (!res.ok) return;

  if (res.active_job) {
    videoHero.style.display = "flex";
    heroTitle.textContent = fallbackTitle || idOrUrl;
    heroSub.textContent = "...";
    notCachedBox.style.display = "none";
    workspace.style.display = "none";
    pollJob(res.active_job.job_id);
    return;
  }

  if (res.cached && res.state) {
    renderState(res.state);
  } else {
    currentState = null;
    currentUrl = idOrUrl.startsWith("http") ? idOrUrl : `https://www.youtube.com/watch?v=${idOrUrl}`;
    videoHero.style.display = "flex";
    heroThumb.src = "";
    heroTitle.textContent = (fallbackTitle || "YouTube Video").replace(/\s*-\s*YouTube$/i, "");
    heroSub.textContent = "";
    notCachedBox.style.display = "block";
    workspace.style.display = "none";
  }
}

function renderState(state) {
  currentState = state;
  currentVideoId = state.video_id;
  currentUrl = state.meta?.url || `https://www.youtube.com/watch?v=${state.video_id}`;

  notCachedBox.style.display = "none";
  spProgressWrap.classList.remove("active");
  workspace.style.display = "block";
  videoHero.style.display = "flex";

  heroThumb.src = state.meta?.thumbnail || "";
  heroTitle.textContent = state.meta?.raw_title || state.meta?.title || "";
  heroSub.textContent = `${fmtTime(state.meta?.duration || 0)} · ${state.exported_files?.length || 0} MP3`;

  const isEn = I18N.getLang() === "en";
  const stratMap = isEn
    ? { ai: "🧠 CPU AI Split", chapters: "📑 Chapters", timestamps: "📝 Timestamps", custom_timestamps: "📋 Custom", single: "1️⃣ Single" }
    : { ai: "🧠 CPU 聲音模型", chapters: "📑 原片章節", timestamps: "📝 簡介時間軸", custom_timestamps: "📋 自訂時間軸", single: "1️⃣ 整段單首" };
  strategyTag.textContent = stratMap[state.used_strategy] || state.used_strategy || "";

  metaArtist.value = state.meta?.artist || "";
  metaAlbum.value = state.meta?.album || state.meta?.title || "";
  metaYear.value = state.meta?.year || "";
  spOutputDir.value = state.base_output_dir || "";
  spQuality.value = state.quality || "320k";
  chkSubfolder.checked = state.subfolder_for_multi !== false;
  chkFade.checked = state.fade_edges !== false;

  const p = state.split_params || {};
  if (p.min_song_sec !== undefined) { slMinSong.value = p.min_song_sec; valMinSong.textContent = `${p.min_song_sec}s`; }
  if (p.speech_thresh !== undefined) { slSpeech.value = p.speech_thresh; valSpeech.textContent = p.speech_thresh; }
  if (p.music_thresh !== undefined) { slMusic.value = p.music_thresh; valMusic.textContent = p.music_thresh; }
  if (p.merge_gap_sec !== undefined) { slMerge.value = p.merge_gap_sec; valMerge.textContent = `${p.merge_gap_sec}s`; }
  if (p.pad_start_sec !== undefined) { slPadStart.value = p.pad_start_sec; valPadStart.textContent = `${p.pad_start_sec}s`; }
  if (p.pad_end_sec !== undefined) { slPadEnd.value = p.pad_end_sec; valPadEnd.textContent = `${p.pad_end_sec}s`; }
  chkRequireVocals.checked = p.require_vocals !== false;

  renderTimeline();
  renderTrackList();
}

function renderTimeline() {
  if (!currentState) return;
  const W = canvas.width;
  const H = canvas.height;
  ctx.clearRect(0, 0, W, H);
  ctx.fillStyle = "#0b1220";
  ctx.fillRect(0, 0, W, H);

  const tl = currentState.timeline || [];
  const dur = Number(currentState.meta?.duration || 1);

  if (tl.length > 0) {
    const bw = W / tl.length;
    for (let i = 0; i < tl.length; i++) {
      const bin = tl[i];
      let color = "#334155";
      let amp = 0.25;
      if (bin.k === "m") {
        color = "#10b981";
        amp = Math.max(0.35, Math.min(0.95, bin.m * 1.35));
      } else if (bin.k === "s") {
        color = "#f59e0b";
        amp = Math.max(0.3, Math.min(0.85, bin.s * 1.25));
      }
      const bh = amp * (H - 18);
      ctx.fillStyle = color;
      ctx.fillRect(i * bw, H - bh - 4, Math.max(1.2, bw - 0.5), bh);
    }
  }

  const segs = currentState.segments || [];
  for (const s of segs) {
    if (!s.enabled) continue;
    const x1 = (s.start / dur) * W;
    const x2 = (s.end / dur) * W;
    ctx.fillStyle = "rgba(56, 189, 248, 0.24)";
    ctx.fillRect(x1, 0, Math.max(2, x2 - x1), H);
    ctx.fillStyle = "#38bdf8";
    ctx.fillRect(x1, 0, Math.max(2, x2 - x1), 7);
  }
}

canvas.addEventListener("click", async (ev) => {
  if (!currentState || !currentState.meta?.duration) return;
  const rect = canvas.getBoundingClientRect();
  const ratio = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
  const targetSec = ratio * currentState.meta.duration;
  await sendToActiveTab({ type: "YT_SEEK", seconds: targetSec, play: true });
});

function renderTrackList() {
  trackListEl.innerHTML = "";
  if (!currentState) return;
  const segs = currentState.segments || [];
  let trackNo = 0;

  segs.forEach((seg, idx) => {
    if (seg.enabled) trackNo += 1;
    const div = document.createElement("div");
    div.className = "track-item" + (seg.enabled ? "" : " disabled");

    const durSec = Math.max(0, (Number(seg.end) || 0) - (Number(seg.start) || 0));

    div.innerHTML = `
      <div class="track-top">
        <input type="checkbox" class="seg-chk" ${seg.enabled ? "checked" : ""}>
        <span class="track-num">${seg.enabled ? "#" + String(trackNo).padStart(2, "0") : I18N.t("sp_skip")}</span>
        <div class="time-group">
          <input type="text" class="time-input seg-start" value="${fmtTime(seg.start)}">
          <button class="btn btn-xs seg-play-start">${I18N.t("sp_play_s")}</button>
          <button class="btn btn-xs seg-grab-start">📍</button>
        </div>
        <span class="muted">➡️</span>
        <div class="time-group">
          <input type="text" class="time-input seg-end" value="${fmtTime(seg.end)}">
          <button class="btn btn-xs seg-play-end">${I18N.t("sp_play_e")}</button>
          <button class="btn btn-xs seg-grab-end">📍</button>
        </div>
        <span class="muted" style="margin-left:auto;">${Math.round(durSec)}s</span>
        <button class="btn btn-xs seg-del" style="color:#fca5a5;">✕</button>
      </div>
      <div class="row" style="margin-bottom:4px;">
        <input type="text" class="seg-title" value="${escapeAttr(seg.title || "")}" placeholder="${escapeAttr(I18N.t("ph_title"))}" style="flex:1;">
      </div>
      <div class="row" style="margin-bottom:4px;">
        <input type="text" class="seg-artist" value="${escapeAttr(seg.artist || "")}" placeholder="${escapeAttr(I18N.t("ph_artist"))}" style="flex:1;">
        <input type="text" class="seg-album" value="${escapeAttr(seg.album !== undefined ? seg.album : (metaAlbum.value || ""))}" placeholder="${escapeAttr(I18N.t("ph_album"))}" style="flex:1;">
      </div>
      <div class="row">
        <input type="text" class="seg-composer" value="${escapeAttr(seg.composer || "")}" placeholder="${escapeAttr(I18N.t("ph_comp"))}" style="flex:1; font-size:11.5px;">
        <input type="text" class="seg-copyright" value="${escapeAttr(seg.copyright || "")}" placeholder="${escapeAttr(I18N.t("ph_copy"))}" style="flex:1; font-size:11.5px;">
      </div>
    `;

    div.querySelector(".seg-chk").addEventListener("change", (e) => {
      seg.enabled = e.target.checked;
      renderTrackList();
      renderTimeline();
    });
    div.querySelector(".seg-start").addEventListener("change", (e) => {
      seg.start = Number(parseTimeStr(e.target.value).toFixed(1));
      e.target.value = fmtTime(seg.start);
      renderTimeline();
      renderTrackList();
    });
    div.querySelector(".seg-end").addEventListener("change", (e) => {
      seg.end = Number(parseTimeStr(e.target.value).toFixed(1));
      e.target.value = fmtTime(seg.end);
      renderTimeline();
      renderTrackList();
    });
    div.querySelector(".seg-title").addEventListener("input", (e) => { seg.title = e.target.value; });
    div.querySelector(".seg-artist").addEventListener("input", (e) => { seg.artist = e.target.value; });
    div.querySelector(".seg-album").addEventListener("input", (e) => { seg.album = e.target.value; });
    div.querySelector(".seg-composer").addEventListener("input", (e) => { seg.composer = e.target.value; });
    div.querySelector(".seg-copyright").addEventListener("input", (e) => { seg.copyright = e.target.value; });

    div.querySelector(".seg-play-start").addEventListener("click", () => {
      sendToActiveTab({ type: "YT_SEEK", seconds: seg.start, play: true });
    });
    div.querySelector(".seg-play-end").addEventListener("click", () => {
      const seekTo = Math.max(seg.start, (Number(seg.end) || 0) - 3.0);
      sendToActiveTab({ type: "YT_SEEK", seconds: seekTo, play: true });
    });
    div.querySelector(".seg-grab-start").addEventListener("click", async () => {
      const ctxInfo = await sendToActiveTab({ type: "YT_GET_CONTEXT" });
      if (ctxInfo && typeof ctxInfo.currentTime === "number") {
        seg.start = ctxInfo.currentTime;
        renderTrackList();
        renderTimeline();
      }
    });
    div.querySelector(".seg-grab-end").addEventListener("click", async () => {
      const ctxInfo = await sendToActiveTab({ type: "YT_GET_CONTEXT" });
      if (ctxInfo && typeof ctxInfo.currentTime === "number") {
        seg.end = ctxInfo.currentTime;
        renderTrackList();
        renderTimeline();
      }
    });
    div.querySelector(".seg-del").addEventListener("click", () => {
      currentState.segments.splice(idx, 1);
      renderTrackList();
      renderTimeline();
    });

    trackListEl.appendChild(div);
  });

  segHeadText.textContent = I18N.t("sp_seg_head", { n: trackNo });
}

function escapeAttr(s) {
  return String(s).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
}

btnInitialDownload.addEventListener("click", async () => {
  if (!currentUrl) return;
  btnInitialDownload.disabled = true;
  spProgressWrap.classList.add("active");
  spProgressFill.style.width = "5%";
  spStatusMsg.textContent = I18N.t("starting_job");

  const res = await api("/api/one-click", "POST", { url: currentUrl });
  if (!res.ok) {
    btnInitialDownload.disabled = false;
    spStatusMsg.textContent = `❌ ${res.error}`;
    return;
  }
  pollJob(res.job_id);
});

function pollJob(jobId) {
  if (activePoll) clearInterval(activePoll);
  spProgressWrap.classList.add("active");

  activePoll = setInterval(async () => {
    const res = await api(`/api/jobs/${jobId}`);
    if (!res.ok || !res.job) return;
    const j = res.job;
    spProgressFill.style.width = `${Math.max(5, j.progress || 0)}%`;
    spStatusMsg.textContent = j.message || "";

    if (j.status === "done") {
      clearInterval(activePoll);
      btnInitialDownload.disabled = false;
      await refreshBackendStatus();
      if (j.result) renderState(j.result);
    } else if (j.status === "error") {
      clearInterval(activePoll);
      btnInitialDownload.disabled = false;
      spStatusMsg.textContent = `❌ ${j.error || j.message}`;
    }
  }, 750);
}

btnRecomputeAI.addEventListener("click", async () => {
  if (!currentVideoId) return;
  btnRecomputeAI.disabled = true;
  const res = await api("/api/recompute", "POST", {
    video_id: currentVideoId,
    mode: "ai",
    meta: {
      artist: metaArtist.value.trim(),
      album: metaAlbum.value.trim(),
      year: metaYear.value.trim(),
    },
    split_params: {
      min_song_sec: Number(slMinSong.value),
      speech_thresh: Number(slSpeech.value),
      music_thresh: Number(slMusic.value),
      merge_gap_sec: Number(slMerge.value),
      pad_start_sec: Number(slPadStart.value),
      pad_end_sec: Number(slPadEnd.value),
      require_vocals: chkRequireVocals.checked,
    },
  });
  btnRecomputeAI.disabled = false;
  if (res.ok && res.state) {
    renderState(res.state);
  } else {
    alert(res.error || "Error");
  }
});

btnScanOCR.addEventListener("click", async () => {
  if (!currentVideoId || !currentState) return;
  btnScanOCR.disabled = true;
  btnScanOCR.textContent = I18N.t("sp_btn_ocr_busy");
  const res = await api("/api/recompute", "POST", {
    video_id: currentVideoId,
    mode: "ocr",
    segments: currentState.segments,
  });
  btnScanOCR.disabled = false;
  btnScanOCR.textContent = I18N.t("sp_btn_ocr");
  if (res.ok && res.state) {
    renderState(res.state);
    reexportMsg.textContent = `✨ Matched ${res.state.ocr_matched_count || 0} track(s)!`;
  } else {
    alert(res.error || "OCR Error");
  }
});

btnUseChapters.addEventListener("click", async () => {
  if (!currentVideoId) return;
  const res = await api("/api/recompute", "POST", { video_id: currentVideoId, mode: "chapters" });
  if (res.ok && res.state) renderState(res.state);
  else alert(res.error || "No chapters found");
});

btnUseSingle.addEventListener("click", async () => {
  if (!currentVideoId) return;
  const res = await api("/api/recompute", "POST", { video_id: currentVideoId, mode: "single" });
  if (res.ok && res.state) renderState(res.state);
});

btnGrabSelection.addEventListener("click", async () => {
  const ctxInfo = await sendToActiveTab({ type: "YT_GET_CONTEXT" });
  if (ctxInfo && ctxInfo.selectedText) {
    customTsText.value = ctxInfo.selectedText;
  }
});

btnParseTs.addEventListener("click", async () => {
  if (!currentVideoId) return;
  const res = await api("/api/recompute", "POST", {
    video_id: currentVideoId,
    mode: "timestamps_text",
    timestamps_text: customTsText.value,
  });
  if (res.ok && res.state) renderState(res.state);
  else alert(res.error || "Parse error");
});

spBtnPickDir.addEventListener("click", async () => {
  const res = await api("/api/pick-folder", "POST", {});
  if (res.ok && !res.cancelled && res.output_dir) spOutputDir.value = res.output_dir;
  else if (!res.ok && res.error) alert(res.error);
});

spBtnOpenDir.addEventListener("click", () => {
  api("/api/open-folder", "POST", { path: spOutputDir.value.trim() });
});

btnOpenActualDir.addEventListener("click", () => {
  const dir = currentState?.actual_output_dir || spOutputDir.value.trim();
  api("/api/open-folder", "POST", { path: dir });
});

btnAddSeg.addEventListener("click", async () => {
  if (!currentState) return;
  const ctxInfo = await sendToActiveTab({ type: "YT_GET_CONTEXT" });
  const st = ctxInfo?.currentTime || 0;
  const dur = currentState.meta?.duration || st + 180;
  currentState.segments.push({
    start: st,
    end: Math.min(dur, st + 180),
    title: `Track ${currentState.segments.length + 1}`,
    artist: metaArtist.value.trim(),
    album: metaAlbum.value.trim(),
    enabled: true,
    kind: "song",
    source: "manual",
  });
  renderTrackList();
  renderTimeline();
});

btnCheckAll.addEventListener("click", () => {
  if (!currentState) return;
  const allOn = currentState.segments.every((s) => s.enabled);
  currentState.segments.forEach((s) => (s.enabled = !allOn));
  renderTrackList();
  renderTimeline();
});

btnReexport.addEventListener("click", async () => {
  if (!currentVideoId || !currentState) return;
  btnReexport.disabled = true;
  btnReexport.textContent = I18N.t("sp_reexport_busy");
  reexportMsg.textContent = "";

  const res = await api("/api/reexport", "POST", {
    video_id: currentVideoId,
    meta: {
      artist: metaArtist.value.trim(),
      album: metaAlbum.value.trim(),
      year: metaYear.value.trim(),
    },
    segments: currentState.segments,
    quality: spQuality.value,
    output_dir: spOutputDir.value.trim(),
    subfolder_for_multi: chkSubfolder.checked,
    fade_edges: chkFade.checked,
    replace_previous: true,
  });

  btnReexport.disabled = false;
  btnReexport.textContent = I18N.t("sp_reexport");

  if (res.ok && res.state) {
    renderState(res.state);
    reexportMsg.textContent = `✅ ${res.state.exported_files?.length || 0} MP3 ➡️ ${res.state.actual_output_dir}`;
  } else {
    reexportMsg.textContent = `❌ ${res.error || "Error"}`;
  }
});

btnDownloadZip.addEventListener("click", () => {
  if (!currentVideoId) return;
  window.open(`${BACKEND}/api/download-zip/${encodeURIComponent(currentVideoId)}`, "_blank");
});

cachedSelect.addEventListener("change", syncWithCurrentSelection);
btnSyncTab.addEventListener("click", () => {
  cachedSelect.value = "";
  syncWithCurrentSelection();
});

btnClearCache.addEventListener("click", async () => {
  if (!confirm(I18N.t("confirm_clear"))) return;
  const r = await api("/api/clear-cache", "POST", {});
  if (r.ok) {
    currentState = null;
    workspace.style.display = "none";
    await syncWithCurrentSelection();
  }
});

chrome.tabs.onActivated.addListener(() => {
  if (!cachedSelect.value) syncWithCurrentSelection();
});

chrome.tabs.onUpdated.addListener((_tabId, changeInfo, tab) => {
  if (!cachedSelect.value && changeInfo.status === "complete" && tab.active) {
    syncWithCurrentSelection();
  }
});

(async () => {
  await I18N.initLang();
  bindSliderLabels();
  applyAllLang();
  await syncWithCurrentSelection();
})();
