(() => {
  const DICT = {
    zh: {
      toggle_btn: "🌐 EN",
      checking: "檢查連線中...",
      offline_badge: "未連線",
      ready_badge: "本機引擎就緒",
      ready_sp: "引擎就緒 · 快取 {mb} MB",
      offline_title: "⚠️ 本機背景引擎未啟動",
      offline_desc: "請先雙擊執行資料夾內嘅 start-backend.bat（或無視窗版 start-hidden.vbs），首次使用請行 setup.bat。",
      url_label: "YouTube 影片或歌單網址（自動讀取當前分頁）",
      out_dir_label: "下載目標資料夾",
      pick_btn: "📂 揀",
      open_btn: "📁 開",
      open_dir_full: "📁 開資料夾",
      quality_label: "MP3 音質",
      q_320: "320 kbps (最高音質)",
      q_v0: "V0 VBR (動態高質)",
      q_256: "256 kbps",
      q_192: "192 kbps (平衡)",
      q_128: "128 kbps (細檔)",
      split_mode_label: "分段剪輯模式",
      sm_auto: "智能切歌 (章節 / AI濾講嘢)",
      sm_single: "唔切歌 (整段單一 MP3)",
      sm_ai: "強制 AI 認歌 (濾講嘢/純音樂)",
      one_click_btn: "🎵 一鍵直出 MP3",
      one_click_single_in_pl: "🎵 一鍵直出當前單片 MP3",
      one_click_pl_btn: "📚 一鍵下載成個歌單 MP3",
      pl_full_btn: "📚 一鍵下載成個歌單",
      pl_prev_btn: "🔍 預覽歌單／揀歌",
      pl_loading: "⏳ 讀取歌單曲目中...",
      pl_toggle: "全選 / 反選",
      pl_dl_sel: "📚 下載已選 {n} 首單曲 MP3",
      pl_meta: "共 {n} 首可下載單曲",
      pl_unavail_note: "（略過 {u} 首私人/已刪）",
      pl_trunc_note: "（上限 {m} 首）",
      pl_unavail_tag: "[私人/無法播放]",
      open_sp_btn: "🎛️ 開右側邊欄（微調切點 / 1秒重切）",
       preparing: "準備中...",
      cached_hint: "✅ 此片已有快取（上次輸出 {n} 首 MP3）。可開側邊欄 1 秒微調重切！",
      need_url_alert: "請先打開一條 YouTube 影片／歌單或者貼入網址！",
      starting_job: "啟動任務中...",

      // Content script buttons
      yt_btn_oneclick: "🎵 一鍵直出 MP3",
      yt_btn_oneclick_tip: "按預設音質與智能切歌設定，直接轉成 MP3 存入目標資料夾",
      yt_btn_pl_full: "📚 一鍵下載歌單 MP3",
      yt_btn_pl_full_tip: "一鍵順序下載此歌單內嘅公開單曲（自動寫入歌單 Album 與曲目序號，存入歌單子資料夾）",
      yt_btn_pl_watch: "📚 下載成個歌單",
      yt_btn_pl_watch_tip: "除當前單片外，一鍵下載網址 list= 入面成個歌單嘅單曲",
      yt_btn_folder: "📂 開資料夾",
      yt_btn_tweak: "🎛️ 微調切點",
      yt_btn_tweak_tip: "開啟右側邊欄：微調切歌參數、改 ID3 歌名、1 秒免重載重切",
      yt_starting: "⏳ 啟動中...",
      yt_offline: "⚠️ 未開背景引擎",
      yt_dl: "⬇️ 下載中 {p}%",
      yt_pl_meta: "⏳ 讀取歌單...",
      yt_pl_dl: "⬇️ 歌單 {d}/{t} ({p}%)",
      yt_ai: "🧠 認歌濾講嘢 {p}%",
      yt_ocr: "🔍 讀畫面歌名 {p}%",
      yt_exp: "✂️ 輸出 MP3 {p}%",
      yt_proc: "⏳ 處理中...",
      yt_done: "✅ 已出 {n} 首 MP3",
      yt_fail: "❌ 失敗 (移上睇原因)",

      // SidePanel
      sp_brand: "🎛️ YT-MP3 微調工作台",
      sp_follow_tab: "-- 跟隨目前 YouTube 分頁 --",
      sp_sync: "🔄 同步",
      sp_clear_cache: "🧹 清快取",
      sp_not_cached: "此影片尚未下載快取音軌。撳下面一鍵下載並直出先：",
      sp_init_dl: "🎵 下載音軌並自動切歌直出 MP3",
      sp_tl_title: "📊 聲音分佈時間軸（撳時間軸可跳播左邊 YouTube）",
      sp_leg_music: "唱歌/音樂",
      sp_leg_speech: "講嘢/講道/旁白",
      sp_leg_sil: "靜音/過場",
      sp_leg_sel: "已選切歌範圍",
      sp_ai_summary: "⚙️ 微調 AI 切歌參數（濾走講道 / 主持講嘢 / 排行榜）",
      sp_sl_min: "最短完整歌曲長度（低過此秒數當碎歌剔走）",
      sp_sl_sp: "講嘢／旁白過濾門檻（愈細愈嚴格踢走講嘢）",
      sp_sl_mus: "音樂靈敏度門檻（愈細愈容易納入輕音樂前奏）",
      sp_sl_merge: "歌內換氣／間奏容忍合併秒數",
      sp_sl_pad_s: "歌頭緩衝",
      sp_sl_pad_e: "歌尾緩衝",
      sp_chk_vocals: "自動排除純音樂／無主唱段落（如奉獻音樂、過場伴奏）",
      sp_btn_reai: "🔄 按新參數重算切歌點",
      sp_btn_ocr: "🔍 讀畫面歌名/版權",
      sp_btn_ocr_busy: "⏳ 讀取畫面歌名中...",
      sp_btn_ch: "📑 原片章節",
      sp_btn_single: "1️⃣ 整段",
      sp_ts_summary: "📋 貼上網友留言區歌單時間表解析",
      sp_grab_sel: "🖍️ 捉 YouTube 頁面反白文字",
      sp_parse_ts: "✨ 解析成切歌清單",
      sp_id3_title: "🏷️ ID3 Tag 共用資訊與輸出設定（自動鑲嵌正方形封面）",
      sp_lbl_artist: "預設歌手 (Artist)",
      sp_lbl_album: "專輯 / 崇拜 / 節目名 (Album)",
      sp_lbl_year: "年份",
      sp_chk_sub: "多首歌自動建子資料夾",
      sp_chk_fade: "切口微淡入淡出防爆音",
      sp_seg_head: "✂️ 分段歌單精修（已選 {n} 首）",
      sp_add_seg: "➕ 加一段",
      sp_chk_all: "全選",
      sp_seg_tip: "貼士：撳 ▶頭 跳聽開頭；撳 ▶尾 自動跳去結尾前 3 秒試聽收尾；睇緊畫面啱位撳 📍 即套用目前秒數。",
      sp_reexport: "⚡ 免重載極速重新輸出 MP3（替換舊檔）",
      sp_reexport_busy: "⏳ 正在由快取極速輸出 MP3...",
      sp_open_actual: "📂 打開成品資料夾",
      sp_dl_zip: "⬇️ 瀏覽器下載 (.mp3/.zip)",
      sp_skip: "略過",
      sp_play_s: "▶頭",
      sp_play_e: "▶尾",
      ph_title: "歌曲名稱 (Title)",
      ph_artist: "歌手 / 版權團契 (Artist)",
      ph_album: "專輯 (Album)",
      ph_comp: "曲、詞 (Composer ID3)",
      ph_copy: "版權 (Copyright ID3)",
      confirm_clear: "確定清空本機所有音軌快取？清空後如需重切舊片要重新下載一次。",
    },
    en: {
      toggle_btn: "🌐 繁",
      checking: "Connecting...",
      offline_badge: "Offline",
      ready_badge: "Engine Ready",
      ready_sp: "Ready · Cache {mb} MB",
      offline_title: "⚠️ Local Companion Engine Offline",
      offline_desc: "Double-click start-backend.bat (or silent start-hidden.vbs). First-time users: run setup.bat.",
      url_label: "YouTube Video or Playlist URL (auto-detected)",
      out_dir_label: "Target Output Folder",
      pick_btn: "📂 Browse",
      open_btn: "📁 Open",
      open_dir_full: "📂 Open Folder",
      quality_label: "MP3 Quality",
      q_320: "320 kbps (Best)",
      q_v0: "V0 VBR (High Dynamic)",
      q_256: "256 kbps",
      q_192: "192 kbps (Balanced)",
      q_128: "128 kbps (Compact)",
      split_mode_label: "Split Mode",
      sm_auto: "Smart Split (Chapters / AI Filter)",
      sm_single: "Full Video (Single MP3)",
      sm_ai: "Force AI Song Split (Skip Talk/BGM)",
      one_click_btn: "🎵 1-Click Direct MP3",
      one_click_single_in_pl: "🎵 1-Click Current Video MP3",
      one_click_pl_btn: "📚 1-Click Full Playlist MP3",
      pl_full_btn: "📚 Download Full Playlist",
      pl_prev_btn: "🔍 Preview / Pick Songs",
      pl_loading: "⏳ Loading playlist...",
      pl_toggle: "Toggle All",
      pl_dl_sel: "📚 Download Selected ({n}) MP3s",
      pl_meta: "{n} playable track(s)",
      pl_unavail_note: " ({u} unavailable skipped)",
      pl_trunc_note: " (max {m})",
      pl_unavail_tag: "[Unavailable]",
      open_sp_btn: "🎛️ Open Side Panel (Edit Cuts / 1s Re-cut)",
      preparing: "Preparing...",
      cached_hint: "✅ Cached locally (last exported {n} MP3s). Open Side Panel for instant 1s re-cut!",
      need_url_alert: "Please open a YouTube video/playlist or paste a valid URL first!",
      starting_job: "Starting task...",

      yt_btn_oneclick: "🎵 1-Click MP3",
      yt_btn_oneclick_tip: "Download & split into tagged MP3s using your saved folder and quality settings",
      yt_btn_pl_full: "📚 1-Click Playlist MP3",
      yt_btn_pl_full_tip: "Download all playable tracks in this playlist as tagged MP3s into a playlist subfolder",
      yt_btn_pl_watch: "📚 Download Playlist",
      yt_btn_pl_watch_tip: "Download the entire playlist (list=...) instead of only the current video",
      yt_btn_folder: "📂 Open Folder",
      yt_btn_tweak: "🎛️ Edit & Re-cut",
      yt_btn_tweak_tip: "Open Side Panel: fine-tune song cuts, edit ID3 tags, and re-export in 1 second",
      yt_starting: "⏳ Starting...",
      yt_offline: "⚠️ Start Backend First",
      yt_dl: "⬇️ Downloading {p}%",
      yt_pl_meta: "⏳ Reading Playlist...",
      yt_pl_dl: "⬇️ Playlist {d}/{t} ({p}%)",
      yt_ai: "🧠 Detecting Songs {p}%",
      yt_ocr: "🔍 Reading Screen Titles {p}%",
      yt_exp: "✂️ Exporting MP3 {p}%",
      yt_proc: "⏳ Processing...",
      yt_done: "✅ Saved {n} MP3(s)",
      yt_fail: "❌ Failed (hover for details)",

      sp_brand: "🎛️ YT-MP3 Studio",
      sp_follow_tab: "-- Follow Active YouTube Tab --",
      sp_sync: "🔄 Sync",
      sp_clear_cache: "🧹 Clear Cache",
      sp_not_cached: "Audio not cached yet. Click below to download & auto-split into MP3s:",
      sp_init_dl: "🎵 Download Audio & Auto-Export MP3s",
      sp_tl_title: "📊 Audio Timeline (Click bar to seek YouTube player)",
      sp_leg_music: "Singing/Music",
      sp_leg_speech: "Speech/Sermon/MC",
      sp_leg_sil: "Silence/Gap",
      sp_leg_sel: "Selected Songs",
      sp_ai_summary: "⚙️ Fine-Tune AI Song Detection (Filter Sermon / MC / Countdown)",
      sp_sl_min: "Min Song Length (shorter clips skipped)",
      sp_sl_sp: "Speech Rejection Threshold (lower = stricter)",
      sp_sl_mus: "Music Sensitivity (lower = catches soft intros)",
      sp_sl_merge: "Bridge Brief Pauses Within Song",
      sp_sl_pad_s: "Intro Padding",
      sp_sl_pad_e: "Outro Padding",
      sp_chk_vocals: "Exclude pure instrumental / non-vocal BGM (e.g. offering prelude)",
      sp_btn_reai: "🔄 Recompute Cuts",
      sp_btn_ocr: "🔍 Read Screen Song Titles",
      sp_btn_ocr_busy: "⏳ Scanning Screen Titles...",
      sp_btn_ch: "📑 Video Chapters",
      sp_btn_single: "1️⃣ Full Single",
      sp_ts_summary: "📋 Paste Comment Tracklist Timestamps",
      sp_grab_sel: "🖍️ Grab Highlighted Text on Page",
      sp_parse_ts: "✨ Parse Timestamps",
      sp_id3_title: "🏷️ Shared ID3 Metadata & Output Options (Auto Square Cover)",
      sp_lbl_artist: "Default Artist",
      sp_lbl_album: "Album / Service / Show",
      sp_lbl_year: "Year",
      sp_chk_sub: "Create subfolder for multi-song splits",
      sp_chk_fade: "Subtle edge fade-in/out (anti-pop)",
      sp_seg_head: "✂️ Tracklist Editor ({n} selected)",
      sp_add_seg: "➕ Add Track",
      sp_chk_all: "Toggle All",
      sp_seg_tip: "Tip: Click ▶Start to preview intro, ▶End to hear last 3s, or 📍 to grab current YouTube playhead time.",
      sp_reexport: "⚡ Instant Re-Export MP3s from Cache (Replace Old)",
      sp_reexport_busy: "⏳ Exporting MP3s from cache...",
      sp_open_actual: "📂 Open Output Folder",
      sp_dl_zip: "⬇️ Browser Download (.mp3/.zip)",
      sp_skip: "Skip",
      sp_play_s: "▶Start",
      sp_play_e: "▶End",
      ph_title: "Song Title",
      ph_artist: "Artist / Ministry",
      ph_album: "Album",
      ph_comp: "Composer / Lyricist (ID3)",
      ph_copy: "Copyright (ID3)",
      confirm_clear: "Clear all cached audio files on disk? Re-cutting old videos will require re-downloading.",
    },
  };

  function defaultLang() {
    const nav = (navigator.language || "").toLowerCase();
    return nav.startsWith("zh") ? "zh" : "en";
  }

  let currentLang = defaultLang();

  async function initLang() {
    try {
      if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
        const res = await chrome.storage.local.get("ui_lang");
        if (res && (res.ui_lang === "zh" || res.ui_lang === "en")) {
          currentLang = res.ui_lang;
          return currentLang;
        }
      }
    } catch {}
    try {
      const saved = localStorage.getItem("ytmp3_lang");
      if (saved === "zh" || saved === "en") currentLang = saved;
    } catch {}
    return currentLang;
  }

  async function setLang(lang) {
    currentLang = lang === "en" ? "en" : "zh";
    try {
      if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
        await chrome.storage.local.set({ ui_lang: currentLang });
      }
    } catch {}
    try {
      localStorage.setItem("ytmp3_lang", currentLang);
    } catch {}
    return currentLang;
  }

  function t(key, vars = {}) {
    const pack = DICT[currentLang] || DICT.zh;
    let str = pack[key] !== undefined ? pack[key] : (DICT.zh[key] || key);
    for (const [k, v] of Object.entries(vars)) {
      str = str.replace(`{${k}}`, String(v));
    }
    return str;
  }

  function applyDom(root = document) {
    root.querySelectorAll("[data-i18n]").forEach((el) => {
      el.textContent = t(el.getAttribute("data-i18n"));
    });
    root.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
      el.setAttribute("placeholder", t(el.getAttribute("data-i18n-placeholder")));
    });
    root.querySelectorAll("[data-i18n-title]").forEach((el) => {
      el.setAttribute("title", t(el.getAttribute("data-i18n-title")));
    });
  }

  window.YTMP3_I18N = {
    initLang,
    setLang,
    getLang: () => currentLang,
    toggleLang: () => setLang(currentLang === "zh" ? "en" : "zh"),
    t,
    applyDom,
  };
})();
