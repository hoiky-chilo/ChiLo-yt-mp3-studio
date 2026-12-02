(() => {
  const I18N = window.YTMP3_I18N;
  let currentPageKey = null;
  let activeVideoPollTimer = null;
  let activePlaylistPollTimer = null;
  let lastOutputDir = null;

  I18N.initLang();
  if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.onChanged) {
    chrome.storage.onChanged.addListener((changes) => {
      if (changes.ui_lang) {
        I18N.initLang().then(() => refreshButtonLabels());
      }
    });
  }

  function clearPolls() {
    if (activeVideoPollTimer) {
      clearInterval(activeVideoPollTimer);
      activeVideoPollTimer = null;
    }
    if (activePlaylistPollTimer) {
      clearInterval(activePlaylistPollTimer);
      activePlaylistPollTimer = null;
    }
  }

  function refreshButtonLabels() {
    const bar = document.getElementById("ytmp3-studio-bar");
    if (!bar) return;
    bar.querySelectorAll("button").forEach((btn) => {
      const role = btn.getAttribute("data-role");
      if (btn.classList.contains("is-running")) return;
      if (role === "oneclick") {
        btn.textContent = I18N.t("yt_btn_oneclick");
        btn.title = I18N.t("yt_btn_oneclick_tip");
      } else if (role === "playlist_watch") {
        btn.textContent = I18N.t("yt_btn_pl_watch");
        btn.title = I18N.t("yt_btn_pl_watch_tip");
      } else if (role === "playlist_main") {
        btn.textContent = I18N.t("yt_btn_pl_full");
        btn.title = I18N.t("yt_btn_pl_full_tip");
      } else if (role === "folder") {
        btn.textContent = I18N.t("yt_btn_folder");
      } else if (role === "tweak") {
        btn.textContent = I18N.t("yt_btn_tweak");
        btn.title = I18N.t("yt_btn_tweak_tip");
      }
    });
  }

  function getPageContextFromLocation() {
    try {
      const u = new URL(location.href);
      let videoId = null;
      if (u.pathname === "/watch") {
        videoId = u.searchParams.get("v");
      } else {
        const m = u.pathname.match(/^\/(?:live|shorts)\/([A-Za-z0-9_-]{11})/);
        if (m) videoId = m[1];
      }
      const rawList = u.searchParams.get("list");
      const listId = rawList && /^[A-Za-z0-9_-]{2,128}$/.test(rawList) ? rawList : null;
      const isMix = !listId || ["WL", "LL", "LM"].includes(listId) || (listId.startsWith("RD") && !listId.startsWith("RDCLAK"));
      const hasUserPlaylist = Boolean(listId && !isMix);
      const isPlaylistPage = u.pathname === "/playlist" && hasUserPlaylist && !videoId;
      return { videoId, listId, hasUserPlaylist, isPlaylistPage };
    } catch {
      return { videoId: null, listId: null, hasUserPlaylist: false, isPlaylistPage: false };
    }
  }

  function getVideoIdFromLocation() {
    return getPageContextFromLocation().videoId;
  }

  function backendFetch(path, method = "GET", body = undefined) {
    return new Promise((resolve) => {
      chrome.runtime.sendMessage({ type: "BACKEND_FETCH", path, method, body }, (resp) => {
        if (chrome.runtime.lastError) {
          resolve({ ok: false, error: chrome.runtime.lastError.message });
        } else {
          resolve(resp || { ok: false, error: "No response" });
        }
      });
    });
  }

  function findVisibleAnchor(selectors) {
    for (const sel of selectors) {
      const nodes = document.querySelectorAll(sel);
      for (const el of nodes) {
        if (el && el.offsetParent !== null) return el;
      }
    }
    return null;
  }

  function triggerJobOnButton(btn, btnFolder, payload, isPlaylist) {
    if (btn.classList.contains("is-running")) return;
    btn.classList.remove("is-error");
    btn.classList.add("is-running");
    btn.textContent = I18N.t("yt_starting");

    backendFetch("/api/one-click", "POST", payload).then((res) => {
      if (!res || !res.ok) {
        btn.classList.remove("is-running");
        btn.classList.add("is-error");
        btn.textContent = res?.offline ? I18N.t("yt_offline") : I18N.t("yt_fail");
        btn.title = res?.error || "";
        return;
      }
      pollJob(res.job_id, btn, btnFolder, isPlaylist);
    });
  }

  function ensureButtonsInjected() {
    const ctx = getPageContextFromLocation();
    const existing = document.getElementById("ytmp3-studio-bar");

    if (!ctx.videoId && !ctx.isPlaylistPage) {
      if (existing) {
        existing.remove();
        clearPolls();
        currentPageKey = null;
        lastOutputDir = null;
      }
      return;
    }

    const nextKey = ctx.isPlaylistPage
      ? `playlist:${ctx.listId}`
      : `watch:${ctx.videoId}:${ctx.hasUserPlaylist ? ctx.listId : ""}`;

    if (existing && currentPageKey === nextKey) return;
    if (existing && currentPageKey !== nextKey) {
      existing.remove();
      clearPolls();
      lastOutputDir = null;
    }

    if (ctx.isPlaylistPage) {
      const plAnchor = findVisibleAnchor([
        'ytd-browse[page-subtype="playlist"] yt-page-header-renderer yt-flexible-actions-view-model',
        'ytd-browse[page-subtype="playlist"] .yt-flexible-actions-view-model-wiz',
        'ytd-browse[page-subtype="playlist"] yt-page-header-view-model',
        "ytd-playlist-header-renderer .immersive-header-content .metadata-action-bar",
        "ytd-playlist-header-renderer .metadata-action-bar",
        "ytd-playlist-sidebar-primary-info-renderer #menu",
        "ytmusic-responsive-header-renderer #action-buttons",
        "ytmusic-detail-header-renderer #action-buttons",
      ]);
      if (!plAnchor) return;
      currentPageKey = nextKey;

      const bar = document.createElement("div");
      bar.id = "ytmp3-studio-bar";
      bar.className = "ytmp3-bar ytmp3-bar-playlist";

      const btnPlMain = document.createElement("button");
      btnPlMain.className = "ytmp3-btn ytmp3-btn-primary";
      btnPlMain.setAttribute("data-role", "playlist_main");
      btnPlMain.textContent = I18N.t("yt_btn_pl_full");
      btnPlMain.title = I18N.t("yt_btn_pl_full_tip");

      const btnFolder = document.createElement("button");
      btnFolder.className = "ytmp3-btn ytmp3-btn-secondary";
      btnFolder.setAttribute("data-role", "folder");
      btnFolder.textContent = I18N.t("yt_btn_folder");
      btnFolder.style.display = "none";

      btnPlMain.addEventListener("click", () => {
        triggerJobOnButton(btnPlMain, btnFolder, { url: location.href, playlist_mode: true }, true);
      });
      btnFolder.addEventListener("click", async () => {
        await backendFetch("/api/open-folder", "POST", { path: lastOutputDir || "" });
      });

      bar.appendChild(btnPlMain);
      bar.appendChild(btnFolder);
      plAnchor.appendChild(bar);
      return;
    }

    // Watch / Live / Shorts page
    const anchor =
      document.querySelector("ytd-watch-metadata #top-level-buttons-computed") ||
      document.querySelector("ytd-watch-metadata #actions-inner #menu") ||
      document.querySelector("ytd-watch-metadata #owner") ||
      document.querySelector("#above-the-fold #top-row");

    if (!anchor) return;
    currentPageKey = nextKey;

    const bar = document.createElement("div");
    bar.id = "ytmp3-studio-bar";
    bar.className = "ytmp3-bar";

    const btnOneClick = document.createElement("button");
    btnOneClick.className = "ytmp3-btn ytmp3-btn-primary";
    btnOneClick.setAttribute("data-role", "oneclick");
    btnOneClick.textContent = I18N.t("yt_btn_oneclick");
    btnOneClick.title = I18N.t("yt_btn_oneclick_tip");

    const btnFolder = document.createElement("button");
    btnFolder.className = "ytmp3-btn ytmp3-btn-secondary";
    btnFolder.setAttribute("data-role", "folder");
    btnFolder.textContent = I18N.t("yt_btn_folder");
    btnFolder.style.display = "none";

    const btnTweak = document.createElement("button");
    btnTweak.className = "ytmp3-btn ytmp3-btn-secondary";
    btnTweak.setAttribute("data-role", "tweak");
    btnTweak.textContent = I18N.t("yt_btn_tweak");
    btnTweak.title = I18N.t("yt_btn_tweak_tip");

    // 1A: Primary button on watch page strictly downloads ONLY the current video
    btnOneClick.addEventListener("click", () => {
      triggerJobOnButton(btnOneClick, btnFolder, { url: location.href, playlist_mode: false }, false);
    });

    bar.appendChild(btnOneClick);

    if (ctx.hasUserPlaylist) {
      const btnPlWatch = document.createElement("button");
      btnPlWatch.className = "ytmp3-btn ytmp3-btn-playlist";
      btnPlWatch.setAttribute("data-role", "playlist_watch");
      btnPlWatch.textContent = I18N.t("yt_btn_pl_watch");
      btnPlWatch.title = I18N.t("yt_btn_pl_watch_tip");
      btnPlWatch.addEventListener("click", () => {
        triggerJobOnButton(btnPlWatch, btnFolder, { url: location.href, playlist_mode: true }, true);
      });
      bar.appendChild(btnPlWatch);
    }

    btnFolder.addEventListener("click", async () => {
      await backendFetch("/api/open-folder", "POST", { path: lastOutputDir || "" });
    });

    btnTweak.addEventListener("click", () => {
      chrome.runtime.sendMessage({ type: "OPEN_SIDEPANEL" });
    });

    bar.appendChild(btnFolder);
    bar.appendChild(btnTweak);

    if (anchor.id === "top-level-buttons-computed") {
      anchor.parentElement.insertBefore(bar, anchor);
    } else {
      anchor.appendChild(bar);
    }
  }

  function pollJob(jobId, targetBtn, btnFolder, isPlaylist) {
    if (isPlaylist && activePlaylistPollTimer) clearInterval(activePlaylistPollTimer);
    if (!isPlaylist && activeVideoPollTimer) clearInterval(activeVideoPollTimer);

    const timer = setInterval(async () => {
      const res = await backendFetch(`/api/jobs/${jobId}`);
      if (!res || !res.ok || !res.job) return;
      const job = res.job;

      if (job.status === "running") {
        const pct = Math.round(job.progress || 0);
        if (job.is_playlist) {
          if (job.stage === "playlist_meta") {
            targetBtn.textContent = I18N.t("yt_pl_meta");
          } else {
            const done = (job.playlist_done || 0) + (job.stage === "playlist_downloading" || job.stage === "playlist_exporting" ? 1 : 0);
            const tot = job.playlist_total || "?";
            const shownDone = typeof tot === "number" ? Math.min(done, tot) : done;
            targetBtn.textContent = I18N.t("yt_pl_dl", { d: shownDone, t: tot, p: pct });
          }
        } else if (job.stage === "downloading") {
          targetBtn.textContent = I18N.t("yt_dl", { p: pct });
        } else if (job.stage === "analyzing") {
          targetBtn.textContent = I18N.t("yt_ai", { p: pct });
        } else if (job.stage === "ocr") {
          targetBtn.textContent = I18N.t("yt_ocr", { p: pct });
        } else if (job.stage === "exporting") {
          targetBtn.textContent = I18N.t("yt_exp", { p: pct });
        } else {
          targetBtn.textContent = I18N.t("yt_proc");
        }
        targetBtn.title = job.message || "";
      } else if (job.status === "done") {
        clearInterval(timer);
        if (isPlaylist) activePlaylistPollTimer = null;
        else activeVideoPollTimer = null;
        targetBtn.classList.remove("is-running", "is-error");
        const count = job.result?.exported_files?.length || 1;
        lastOutputDir = job.result?.actual_output_dir || null;
        targetBtn.textContent = I18N.t("yt_done", { n: count });
        targetBtn.title = job.message || "";
        btnFolder.style.display = "inline-flex";
      } else if (job.status === "error") {
        clearInterval(timer);
        if (isPlaylist) activePlaylistPollTimer = null;
        else activeVideoPollTimer = null;
        targetBtn.classList.remove("is-running");
        targetBtn.classList.add("is-error");
        targetBtn.textContent = I18N.t("yt_fail");
        targetBtn.title = job.error || job.message || "";
      }
    }, 750);

    if (isPlaylist) activePlaylistPollTimer = timer;
    else activeVideoPollTimer = timer;
  }

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (!msg || !msg.type) return false;
    const video = document.querySelector("video");

    if (msg.type === "YT_GET_CONTEXT") {
      sendResponse({
        ok: true,
        url: location.href,
        videoId: getVideoIdFromLocation(),
        title: document.title.replace(/\s*-\s*YouTube$/i, ""),
        currentTime: video ? Number(video.currentTime.toFixed(1)) : 0,
        duration: video && isFinite(video.duration) ? Number(video.duration.toFixed(1)) : 0,
        selectedText: (window.getSelection()?.toString() || "").trim(),
      });
      return false;
    }

    if (msg.type === "YT_SEEK") {
      if (video && typeof msg.seconds === "number") {
        video.currentTime = Math.max(0, msg.seconds);
        if (msg.play !== false) {
          video.play().catch(() => {});
        }
        sendResponse({ ok: true, currentTime: video.currentTime });
      } else {
        sendResponse({ ok: false, error: "YouTube player not found" });
      }
      return false;
    }
    return false;
  });

  window.addEventListener("yt-navigate-finish", () => setTimeout(ensureButtonsInjected, 400));
  setInterval(ensureButtonsInjected, 1800);
  setTimeout(ensureButtonsInjected, 600);
})();
