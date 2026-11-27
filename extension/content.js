(() => {
  const I18N = window.YTMP3_I18N;
  let currentVideoId = null;
  let activePollTimer = null;
  let lastOutputDir = null;

  I18N.initLang();
  if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.onChanged) {
    chrome.storage.onChanged.addListener((changes) => {
      if (changes.ui_lang) {
        I18N.initLang().then(() => refreshButtonLabels());
      }
    });
  }

  function refreshButtonLabels() {
    const bar = document.getElementById("ytmp3-studio-bar");
    if (!bar) return;
    const [b1, b2, b3] = bar.querySelectorAll("button");
    if (b1 && !b1.classList.contains("is-running")) {
      b1.textContent = I18N.t("yt_btn_oneclick");
      b1.title = I18N.t("yt_btn_oneclick_tip");
    }
    if (b2) b2.textContent = I18N.t("yt_btn_folder");
    if (b3) {
      b3.textContent = I18N.t("yt_btn_tweak");
      b3.title = I18N.t("yt_btn_tweak_tip");
    }
  }

  function getVideoIdFromLocation() {
    try {
      const u = new URL(location.href);
      if (u.pathname === "/watch") return u.searchParams.get("v");
      const m = u.pathname.match(/^\/(?:live|shorts)\/([A-Za-z0-9_-]{11})/);
      return m ? m[1] : null;
    } catch {
      return null;
    }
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

  function ensureButtonsInjected() {
    const vid = getVideoIdFromLocation();
    if (!vid) return;

    const existing = document.getElementById("ytmp3-studio-bar");
    if (existing && currentVideoId === vid) return;
    if (existing && currentVideoId !== vid) {
      existing.remove();
      if (activePollTimer) {
        clearInterval(activePollTimer);
        activePollTimer = null;
      }
      lastOutputDir = null;
    }

    const anchor =
      document.querySelector("ytd-watch-metadata #top-level-buttons-computed") ||
      document.querySelector("ytd-watch-metadata #actions-inner #menu") ||
      document.querySelector("ytd-watch-metadata #owner") ||
      document.querySelector("#above-the-fold #top-row");

    if (!anchor) return;
    currentVideoId = vid;

    const bar = document.createElement("div");
    bar.id = "ytmp3-studio-bar";
    bar.className = "ytmp3-bar";

    const btnOneClick = document.createElement("button");
    btnOneClick.className = "ytmp3-btn ytmp3-btn-primary";
    btnOneClick.textContent = I18N.t("yt_btn_oneclick");
    btnOneClick.title = I18N.t("yt_btn_oneclick_tip");

    const btnFolder = document.createElement("button");
    btnFolder.className = "ytmp3-btn ytmp3-btn-secondary";
    btnFolder.textContent = I18N.t("yt_btn_folder");
    btnFolder.style.display = "none";

    const btnTweak = document.createElement("button");
    btnTweak.className = "ytmp3-btn ytmp3-btn-secondary";
    btnTweak.textContent = I18N.t("yt_btn_tweak");
    btnTweak.title = I18N.t("yt_btn_tweak_tip");

    btnOneClick.addEventListener("click", async () => {
      if (btnOneClick.classList.contains("is-running")) return;
      btnOneClick.classList.remove("is-error");
      btnOneClick.classList.add("is-running");
      btnOneClick.textContent = I18N.t("yt_starting");

      const res = await backendFetch("/api/one-click", "POST", { url: location.href });
      if (!res || !res.ok) {
        btnOneClick.classList.remove("is-running");
        btnOneClick.classList.add("is-error");
        btnOneClick.textContent = res?.offline ? I18N.t("yt_offline") : I18N.t("yt_fail");
        btnOneClick.title = res?.error || "";
        return;
      }
      pollJob(res.job_id, btnOneClick, btnFolder);
    });

    btnFolder.addEventListener("click", async () => {
      await backendFetch("/api/open-folder", "POST", { path: lastOutputDir || "" });
    });

    btnTweak.addEventListener("click", () => {
      chrome.runtime.sendMessage({ type: "OPEN_SIDEPANEL" });
    });

    bar.appendChild(btnOneClick);
    bar.appendChild(btnFolder);
    bar.appendChild(btnTweak);

    if (anchor.id === "top-level-buttons-computed") {
      anchor.parentElement.insertBefore(bar, anchor);
    } else {
      anchor.appendChild(bar);
    }
  }

  function pollJob(jobId, btnOneClick, btnFolder) {
    if (activePollTimer) clearInterval(activePollTimer);
    activePollTimer = setInterval(async () => {
      const res = await backendFetch(`/api/jobs/${jobId}`);
      if (!res || !res.ok || !res.job) return;
      const job = res.job;

      if (job.status === "running") {
        const pct = Math.round(job.progress || 0);
        if (job.stage === "downloading") {
          btnOneClick.textContent = I18N.t("yt_dl", { p: pct });
        } else if (job.stage === "analyzing") {
          btnOneClick.textContent = I18N.t("yt_ai", { p: pct });
        } else if (job.stage === "ocr") {
          btnOneClick.textContent = I18N.t("yt_ocr", { p: pct });
        } else if (job.stage === "exporting") {
          btnOneClick.textContent = I18N.t("yt_exp", { p: pct });
        } else {
          btnOneClick.textContent = I18N.t("yt_proc");
        }
        btnOneClick.title = job.message || "";
      } else if (job.status === "done") {
        clearInterval(activePollTimer);
        activePollTimer = null;
        btnOneClick.classList.remove("is-running", "is-error");
        const count = job.result?.exported_files?.length || 1;
        lastOutputDir = job.result?.actual_output_dir || null;
        btnOneClick.textContent = I18N.t("yt_done", { n: count });
        btnOneClick.title = job.message || "";
        btnFolder.style.display = "inline-flex";
      } else if (job.status === "error") {
        clearInterval(activePollTimer);
        activePollTimer = null;
        btnOneClick.classList.remove("is-running");
        btnOneClick.classList.add("is-error");
        btnOneClick.textContent = I18N.t("yt_fail");
        btnOneClick.title = job.error || job.message || "";
      }
    }, 750);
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
