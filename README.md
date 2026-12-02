# 🎵 ChiLo YT-MP3 Studio

**[🇬🇧 English Guide](#-english-guide) ｜ [🇭🇰 繁體中文指南](#-繁體中文指南)**

---

## 🇬🇧 English Guide

**ChiLo YT-MP3 Studio** is a lightweight, privacy-friendly **Chrome / Edge Extension + Local Companion Engine** that turns YouTube videos, live concerts, TV music shows, and **church worship livestreams** into cleanly tagged MP3 files with **one click** — running **100% on your CPU (no GPU required)**.

### ✨ Key Features
- **🎵 True 1-Click Direct MP3 on YouTube**: Adds a `[🎵 1-Click MP3]` button right below every YouTube video. Select your preferred bitrate (`320 kbps`, `V0 VBR`, `256k`, `192k`, `128k`) and target local folder once — future clicks export straight to your folder.
- **📚 1-Click Playlist & Album Batch Download**:
  - Adds **`[📚 1-Click Playlist MP3]`** directly on YouTube / YouTube Music playlist pages (`/playlist?list=...`), and **`[📚 Download Playlist]`** next to single-video buttons when watching inside a real playlist (ignoring endless `RD...` Radio Mixes).
  - Exports each track as a standalone MP3 with cleaned `Artist - Title`, **Playlist Title as `Album`**, `Track i/N` numbering, and `800×800` square cover art into `<Output Folder>\<Playlist Name>\` — or preview & cherry-pick specific songs in the Extension Popup or `:8788` Web Portal (auto-skips private/deleted videos and already-downloaded tracks, with zero cache bloat).
- **🧠 Smart Song Splitting (Skips Sermons, MC Talk, Pure Instrumental BGM & Countdowns)**:
  - Uses YouTube Chapters or description timestamps when available.
  - When a livestream or TV show has **no chapters**, a bundled 15 MB CPU audio model (`YAMNet` ONNX) automatically isolates **vocal singing performances** while skipping sermons, host interviews, short countdown snippets, and pure-instrumental interludes (e.g., offering music).
- **🔍 On-Screen Song Title, Composer & Copyright OCR**:
  - Automatically reads projected worship slides and music-show title cards (via fast keyframe scanning + 1080p precision OCR, **without downloading the full video**!) to populate **Song Title**, **Artist / Worship Ministry**, **Composer / Lyricist (`TCOM`)**, and **Copyright (`TCOP`)**.
- **🖼️ Complete ID3v2.3 Metadata & Square Cover Art**: Automatically crops the video thumbnail to a crisp `800×800` square cover and writes full ID3v2.3 tags.
- **⚡ 1-Second Instant Re-Cut from Local Cache**: Notice a cut boundary slightly off after listening? Open the **Chrome Side Panel (`🎛️ Edit & Re-cut`)**, click `▶Start` / `▶End` to preview directly on the YouTube player, tweak timestamps or sliders, and re-export updated MP3s in **1–2 seconds** without re-downloading! (Temporary OCR frames leave **0 KB** residue; audio cache auto-cleans after 48 hours.)
- **🌐 Bilingual UI (`English` / `繁體中文`)**: Switch languages anytime with one click (`🌐 EN / 繁`).

---

### 🚀 Quick Installation (Windows 10 / 11 — One-Click Setup)

1. **Download this Repository**:
   - Click the green **`<> Code`** button on GitHub ➡️ **`Download ZIP`**, and extract the ZIP to a permanent folder (e.g. `C:\Tools\ChiLo-yt-mp3-studio`).
2. **Run One-Click Installer (`setup.bat`)**:
   - Double-click **`setup.bat`**.
   - It automatically checks (and installs via Windows `winget` if missing) **Python 3.12** and **FFmpeg**, sets up lightweight Python packages, creates a **Desktop Shortcut (`ChiLo YT-MP3 Studio`)**, starts the background engine silently, and opens the `extension` folder for you!
   - **Deno** (or Node.js) is also installed if missing: yt-dlp uses it to talk to YouTube reliably. Each video is fetched from YouTube only once; re-splits and re-scans reuse the local cache.
   - **Song memory**: songs with no title card on screen are named from their on-screen lyrics, using songs learned from earlier title cards and your own title edits (offline, CPU only). See [docs/SONG_DB.md](docs/SONG_DB.md).
3. **Load the Chrome / Edge Extension (One-Time Only)**:
   - Open Chrome and type `chrome://extensions` in the address bar (or `edge://extensions` on Edge).
   - Toggle ON **"Developer mode"** at the top-right corner.
   - Click **"Load unpacked"** at the top-left corner and select the **`extension`** folder inside `ChiLo-yt-mp3-studio`.
   - *(Tip)* Click the puzzle icon 🧩 in Chrome's toolbar and **Pin** `ChiLo YT-MP3 Studio`!

---

### 💡 Daily Usage

1. **Start the Background Engine**:
   - Double-click the **`ChiLo YT-MP3 Studio`** shortcut on your Desktop (runs silently with `start-hidden.vbs`), or run `start-backend.bat` if you want a status console window. To stop it anytime, run `stop-backend.bat`.
   - *(Optional Auto-Start with Windows)*: Press `Win + R`, type `shell:startup`, press Enter, and copy the Desktop shortcut into that folder.
2. **First-Time Folder Setup**:
   - Click the 🎵 extension icon in Chrome ➡️ click **`📂 Browse`** to pick where your MP3s should be saved, and choose your preferred MP3 quality (`320 kbps` recommended).
3. **1-Click Export & Instant Fine-Tuning**:
   - Open any YouTube video and click **`🎵 1-Click MP3`** below the video player!
   - Need to adjust cut times, song titles, artist, or album? Click **`🎛️ Edit & Re-cut`** to open the Side Panel alongside YouTube, adjust, and click **`⚡ Instant Re-Export MP3s from Cache`**.

---

### 📱 Advanced Optional Guide: Use on Your Phone (iPhone / Android) via Tailscale

Because your PC runs the engine locally, you can optionally connect your phone securely over [Tailscale](https://tailscale.com/) (free private mesh VPN, no port forwarding needed) so your PC processes long videos and streams/downloads finished MP3s straight to your phone!

1. **Install Tailscale** on both your Windows PC and your iPhone / Android phone, signing into the same account. Note your PC's Tailscale IP (starts with `100.x.y.z`, e.g. `100.80.10.20`).
2. **Allow Tailscale Traffic on Windows Firewall (Run Once on PC)**:
   - Right-click Start ➡️ open **PowerShell (Run as Administrator)** and run:
     ```powershell
     New-NetFirewallRule -DisplayName "ChiLo YT-MP3 Studio (Tailscale)" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8788 -RemoteAddress 100.64.0.0/10
     ```
3. **Restart `start-backend.bat`** — it automatically detects and binds your PC's `100.x.y.z` Tailscale IP!
4. **Open on Mobile Browser**:
   - Visit **`http://<Your-PC-Tailscale-IP>:8788`** (make sure it starts with **`http://`**, not `https://`). You can tap **"Add to Home Screen"**!
5. **Bonus — Zero Copy-Paste 1-Tap Share from YouTube Mobile App**:
   - **iPhone (Built-in Shortcuts App)**:
     1. Open **Shortcuts** ➡️ tap **`+`** ➡️ name it `🎵 To MP3` ➡️ tap **ⓘ** at bottom and enable **Show in Share Sheet**.
     2. Add 3 actions: **Get URLs from Input** ➡️ **URL Encode** ➡️ **Open URLs** set to `http://<Your-PC-Tailscale-IP>:8788/?auto=1&url=[URL Encoded Text]`.
   - **Android (Free Open-Source App `HTTP Shortcuts` on Play Store)**:
     1. In `HTTP Shortcuts`, go to **Variables** ➡️ create variable `yt` with **Allow 'Share into...'** and **URL Encode** enabled.
     2. Create a **Browser Shortcut** named `🎵 To MP3` with URL `http://<Your-PC-Tailscale-IP>:8788/?auto=1&url={{yt}}`.
     3. Now in the YouTube app, tap **Share ➡️ HTTP Shortcuts (`🎵 To MP3`)** for instant 1-tap conversion!

---
---

## 🇭🇰 繁體中文指南

**ChiLo YT-MP3 Studio** 係一套輕量、注重私隱嘅 **Chrome / Edge 瀏覽器擴充功能 ＋ 本機背景引擎**，專為單曲、演唱會，特別係 **教會網上崇拜錄影（自動抽敬拜詩歌／回應詩）** 同音樂節目而設。全程 **100% 用普通電腦 CPU 運算（零 GPU 需求）**，一鍵輸出附齊封面與歌名版權標籤嘅 MP3。

### ✨ 核心功能
- **🎵 YouTube 頁面一鍵直出 MP3**：直接喺 YouTube 影片標題下面加入 **`[🎵 一鍵直出 MP3]`** 掣，支援自選音質（`320 kbps`、`V0`、`256k`、`192k`、`128k`）同指定本機儲存資料夾。
- **📚 YouTube 歌單／專輯一鍵批量下載單曲**：
  - 喺 YouTube 及 YouTube Music 歌單頁面（`/playlist?list=...`）直接加入 **`[📚 一鍵下載歌單 MP3]`** 掣；睇緊歌單入面某條片時，原本粒掣維持只下載當前單片，旁邊額外提供 **`[📚 下載成個歌單]`**（自動排除無底洞 `RD...` 電台混合單）。
  - 逐首順序下載並轉成獨立單曲 MP3，自動執靚歌手與歌名、將**歌單名寫入 `Album`**、編排曲目序號（`01. 歌手 - 歌名.mp3` ＋ `Track 1/N`）及鑲嵌 `800×800` 封面，統一存入 `<目標資料夾>\<歌單名>\`。Popup 同 `:8788` 網頁版亦支援 **`🔍 預覽歌單／揀歌`** 勾選指定曲目（自動略過私人／已刪片及已下載檔案，零暫存殘留）。
- **🧠 智能分段切歌（自動跳過講道、主持講嘢、純音樂伴奏及排行榜碎歌）**：
  - 優先讀取原片 Chapters 或簡介時間軸（自動忽略聖經經文章節如 `16:25` 及 `8:00pm` 時間字眼）。
  - 遇到冇時間表嘅崇拜錄影或音樂節目，內附 15 MB 輕量聲音模型（`YAMNet` ONNX）會自動鎖定**有人聲歌唱**嘅完整歌曲，自動跳過講道、主持對話、奉獻純音樂過場同短片段。
- **🔍 自動睇畫面辨識詩歌／歌曲名稱、曲詞與版權**：
  - **唔使下載成條幾 GB 影片**！透過快速關鍵幀掃描 ＋ 1080p 原畫精讀，自動從崇拜字幕卡或音樂節目歌名卡讀出 **歌名 (`Title`)**、**版權機構／敬拜團或歌手 (`Artist`)**、**曲詞作者 (`Composer`)** 同 **版權 (`Copyright`)**，即使字幕員喺歌曲中段或歌前祈禱時出卡都識得自動配對。
- **🖼️ 自動裁切正方形封面 ＋ 完整 ID3v2.3 標籤**：自動將影片縮圖裁成 `800×800` 正方形鑲嵌落 MP3。
- **⚡ 本機快取「1 秒免重載重切」＋ 零垃圾殘留**：聽完 MP3 想微調頭尾切點或改歌名／歌手／專輯？撳 **`🎛️ 微調切點`** 開啟右側邊欄，撳 `▶頭` / `▶尾` 直接聯動左邊 YouTube 試聽，撳「重新輸出」**1–2 秒即由快取重切**，唔使重新下載！（所有 OCR 截圖掃描完即時銷毀 `0 KB` 殘留；音軌快取 48 小時自動清理，亦附 `🧹 清快取` 掣。）
- **🌐 中英雙語介面**：右上角一鍵切換 **`🌐 EN / 繁`**。

---

### 🚀 一鍵安裝教學（Windows 10 / 11 新手 2 分鐘搞掂）

1. **下載程式包**：
   - 撳 GitHub 頁面右上角綠色 **`<> Code`** ➡️ **`Download ZIP`**，將壓縮檔解壓縮去一個固定資料夾（例如 `C:\Tools\ChiLo-yt-mp3-studio`）。
2. **雙擊執行 `setup.bat`（一鍵自動安裝）**：
   - 雙擊資料夾入面嘅 **`setup.bat`**。
   - 腳本會自動檢查你部電腦有冇 `Python` 同 `FFmpeg`（如果未裝，會自動經 Windows 內建 `winget` 幫你裝埋），自動裝齊輕量套件、喺桌面建立 **`ChiLo YT-MP3 Studio` 捷徑**、啟動背景引擎，並自動彈開 `extension` 資料夾！
   - 亦會自動裝 **Deno**（或 Node.js），yt-dlp 靠佢穩定同 YouTube 溝通。每條片只會向 YouTube 攞一次，之後重新分段、重新掃歌名卡都用本機快取。
   - **歌曲記憶**：冇歌名卡嘅歌，會用畫面歌詞同以前讀過嘅歌名卡、你自己改過嘅歌名比對，自動補返歌名（離線、淨用 CPU）。詳情見 [docs/SONG_DB.md](docs/SONG_DB.md)。
3. **喺 Chrome 載入插件（只需做一次）**：
   - 打開 Chrome，喺網址列輸入 `chrome://extensions` 按 Enter（用 Edge 就打 `edge://extensions`）。
   - 開啟右上角 **「開發者模式 (Developer mode)」**。
   - 撳左上角 **「載入未封裝項目 (Load unpacked)」**，揀選剛剛彈出嚟嗰個 **`extension`** 資料夾。
   - *(建議)* 撳瀏覽器右上角拼圖圖示 🧩，將 **ChiLo YT-MP3 Studio** 釘選（Pin）出嚟！

---

### 💡 日常使用方法

1. **啟動背景服務**：
   - 平時開機後雙擊桌面個 **`ChiLo YT-MP3 Studio`** 捷徑（對應無視窗靜音版 `start-hidden.vbs`；想睇黑框狀態可雙擊 `start-backend.bat`；想徹底關閉可雙擊 `stop-backend.bat`）。
   - *(可選：設定開機自動啟動)* 按 `Win + R` 輸入 `shell:startup` 按 Enter，將桌面捷徑抄入去就得。
2. **揀定儲存資料夾**：
   - 撳 Chrome 右上角 🎵 圖示 ➡️ 撳 **`📂 揀`** 揀定你想放 MP3 嘅資料夾同音質（推薦 `320 kbps`）。
3. **一鍵直出與事後微調**：
   - 開任何 YouTube 影片或崇拜錄影，直接撳影片下面粒綠色 **`🎵 一鍵直出 MP3`** 掣！
   - 如果想微調某首歌嘅起止秒數，或者修改 **歌名／歌手／專輯／曲詞／版權**，撳旁邊粒 **`🎛️ 微調切點`** 開啟右側邊欄，執好再撳最底 **`⚡ 免重載極速重新輸出 MP3`**，兩秒即換好新檔。

---

### 📱 進階選配教學：用 Tailscale 喺手機（iPhone / Android）遙距轉 MP3

如果你想喺出街搭車時用手機將 YouTube 轉成 MP3 拉落手機聽，可以選配免費私人虛擬內網工具 [Tailscale](https://tailscale.com/)（唔需要設定路由器 Port Forwarding）：

1. **安裝 Tailscale**：喺屋企部 Windows 電腦同你部手機分別安裝 Tailscale 並登入同一個帳號，記低電腦嘅 Tailscale IP（`100.x.y.z` 開頭）。
2. **Windows 防火牆放行 Tailscale 網段（喺電腦行一次）**：
   - 右鍵「以系統管理員身分執行」打開 **PowerShell**，貼上以下指令按 Enter：
     ```powershell
     New-NetFirewallRule -DisplayName "ChiLo YT-MP3 Studio (Tailscale)" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8788 -RemoteAddress 100.64.0.0/10
     ```
3. **重啟一次背景服務**（雙擊 `start-backend.bat` 或桌面捷徑，程式會自動偵測並綁定電腦嘅 Tailscale IP）。
4. **手機瀏覽器開啟**：
   - 喺手機瀏覽器輸入 **`http://<電腦Tailscale-IP>:8788`**（注意開頭係 **`http://`** 唔係 `https://`），轉完檔即可喺手機網頁直接試聽每首歌或撳 **`⬇️ 存落裝置`**！
5. **終極懶人招 — YouTube App 撳「分享」一鍵直跳免貼網址**：
   - **iPhone（內建「捷徑 Shortcuts」App）**：新增捷徑開啟「在共享表單中顯示」，加入三個動作：**從輸入取得 URL** ➡️ **URL 編碼** ➡️ **打開 URL** 填入 `http://<電腦Tailscale-IP>:8788/?auto=1&url=[URL編碼後的文字]`。
   - **Android（Play Store 免費開源無廣告 App `HTTP Shortcuts`）**：先喺 Variables 開變數 `yt`（勾選 `Allow 'Share into...'` 同 `URL Encode`），再建一個 Browser Shortcut 填入 `http://<電腦Tailscale-IP>:8788/?auto=1&url={{yt}}`。以後睇 YouTube App 撳「分享 ➡️ HTTP Shortcuts」即自動跳去轉 MP3！

---

## ⚠️ Disclaimer / 免責聲明
This tool is for personal use. Only download and convert content that you own, that is licensed for download, or that the copyright holder has allowed you to keep (for example, your own church's livestream with its permission). You are responsible for following YouTube's Terms of Service and the copyright law where you live. Song and copyright tags read from the screen are a convenience and may be wrong; check them before you share any file.

本工具只供個人使用。請只下載及轉換你自己擁有、明確准許下載，或者版權持有人准你保存嘅內容（例如得到你所屬教會同意嘅崇拜錄影）。遵守 YouTube 服務條款同你所在地嘅版權法例，係使用者自己嘅責任。由畫面讀出嚟嘅歌名同版權資料只係方便用，未必準確，分享任何檔案之前請自己核對。

---

## 📦 Third-Party Notices / 第三方元件
- **YAMNet** (`models/yamnet.onnx`, `models/yamnet_class_map.csv`): audio event classifier by Google, from the [TensorFlow Model Garden](https://github.com/tensorflow/models/tree/master/research/audioset/yamnet), licensed under the [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0). This repo ships an ONNX-converted copy of the model. The model is not covered by this project's MIT License.
- **PP-OCRv5 models** (`models/ch_PP-OCRv5_det_mobile.onnx`, `models/ch_PP-OCRv5_rec_mobile.onnx`): text detection / recognition models by [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR), licensed under the [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0), used through [RapidOCR](https://github.com/RapidAI/RapidOCR) (also Apache 2.0). The ONNX copies are bundled so OCR works offline. They are not covered by this project's MIT License.
- **Python packages** listed in `requirements.txt` (including [yt-dlp](https://github.com/yt-dlp/yt-dlp), [RapidOCR](https://github.com/RapidAI/RapidOCR), [OpenCC](https://github.com/yichen0831/opencc-python) and [ONNX Runtime](https://github.com/microsoft/onnxruntime)) are installed by `setup.bat` and keep their own licences.
- **[FFmpeg](https://ffmpeg.org/)** is not bundled; `setup.bat` installs it through `winget`. It keeps its own LGPL/GPL licence.

- **YAMNet**（`models/yamnet.onnx`、`models/yamnet_class_map.csv`）：Google 嘅聲音事件分類模型，出自 [TensorFlow Model Garden](https://github.com/tensorflow/models/tree/master/research/audioset/yamnet)，按 [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) 授權。本 repo 附帶嘅係轉成 ONNX 格式嘅版本，唔受本專案 MIT License 管轄。
- **PP-OCRv5 模型**（`models/ch_PP-OCRv5_det_mobile.onnx`、`models/ch_PP-OCRv5_rec_mobile.onnx`）：[PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) 嘅文字偵測／辨識模型，按 [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) 授權，經 [RapidOCR](https://github.com/RapidAI/RapidOCR)（同為 Apache 2.0）使用。ONNX 檔已附帶，OCR 可離線運作，唔受本專案 MIT License 管轄。
- `requirements.txt` 列出嘅 Python 套件（包括 yt-dlp、RapidOCR、OpenCC、ONNX Runtime）由 `setup.bat` 安裝，各自沿用原本授權。
- **FFmpeg** 冇附帶喺 repo 入面，由 `setup.bat` 經 `winget` 安裝，沿用佢自己嘅 LGPL／GPL 授權。

---

## 📄 License
The code in this repository is released under the [MIT License](LICENSE). Third-party components listed above keep their own licences.
