import os
import sys
import json
import threading
import subprocess
import re
from pathlib import Path
from datetime import datetime

import webview
from gemini_automator import GeminiAutomator
from git_handler import GitHandler
import slide_builder
import quiz_builder
import tts_generator
import sheet_loader
import progress_tracker

BASE_DIR = Path(os.environ.get("VOCAB_PROJECT_DIR", Path(__file__).parent.resolve()))
CONFIG_FILE = BASE_DIR / "config.json"
VERSION_FILE = BASE_DIR / "VERSION"

def get_app_version():
    if VERSION_FILE.exists():
        return VERSION_FILE.read_text(encoding="utf-8").strip()
    return "1.0.0"

class AppAPI:
    def __init__(self):
        self.window = None
        self.is_running = False
        self.latest_html_file = None
        self.latest_quiz_file = None
        self.is_logged_in = False
        self.active_track = "junior"
        self.current_automator = None
        self.pending_file = None
        self.pending_track = "junior"
        self.pending_words = ""
        self.pending_filename = ""

    def stop_generation(self):
        """強制中斷當前生成作業"""
        self._log_js("⚠️ 收到強制中斷請求！正在終止執行...")
        if self.current_automator:
            try:
                self.current_automator.cancel()
            except Exception as e:
                self._log_js(f"終止自動化實例時: {e}")
        
        # 確保關閉可能殘留的自動化瀏覽器進程
        try:
            import subprocess
            subprocess.run(["pkill", "-f", "Google Chrome.*--disable-blink-features"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

        self.is_running = False
        self.window.evaluate_js("window.setRunningState(false)")
        self._status_js("已強制中斷", 0.0)
        return {"status": "ok"}

    def set_window(self, window):
        self.window = window

    def _log_js(self, msg):
        if not self.window:
            return
        ts = datetime.now().strftime("%H:%M:%S")
        safe_msg = json.dumps(f"[{ts}] {msg}")
        self.window.evaluate_js(f"window.appendLog({safe_msg})")

    def _status_js(self, text, prog=None):
        if not self.window:
            return
        safe_text = json.dumps(text)
        p_val = prog if prog is not None else -1
        self.window.evaluate_js(f"window.updateStatus({safe_text}, {p_val})")

    def get_initial_data(self):
        """提供前端初始化所需的資料"""
        cfg = {}
        if CONFIG_FILE.exists():
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        
        words_data = {}
        for track_id in ["junior", "elem"]:
            sample_file = BASE_DIR / f"words_{track_id}.txt"
            if sample_file.exists():
                words_data[track_id] = sample_file.read_text(encoding="utf-8").strip()
            else:
                words_data[track_id] = ""

        git = GitHandler(cfg, repo_dir=BASE_DIR)
        remote_url = git.get_remote_url()

        self.active_track = cfg.get("active_track", "junior")

        tracks_info = {}
        for tid, tinfo in cfg.get("tracks", {}).items():
            if isinstance(tinfo, dict):
                tracks_info[tid] = {
                    "id": tinfo.get("id", tid),
                    "name": tinfo.get("name", tid),
                    "gemini_url": tinfo.get("gemini_url", ""),
                    "badge": tinfo.get("badge", "")
                }

        return {
            "version": get_app_version(),
            "active_track": self.active_track,
            "tracks": tracks_info,
            "words_data": words_data,
            "remote_url": remote_url,
            "has_remote": bool(remote_url)
        }

    def switch_track(self, track_id):
        """切換當前組別 (junior 或 elem)"""
        self.active_track = track_id
        if CONFIG_FILE.exists():
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                cfg["active_track"] = track_id
                with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, ensure_ascii=False, indent=2)
            except Exception:
                pass
        return {"status": "ok", "active_track": track_id}

    def auto_init_login(self):
        """啟動程式時自動執行的背景登入狀態檢測"""
        def _worker():
            try:
                import asyncio
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)

                cfg = {}
                if CONFIG_FILE.exists():
                    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                        cfg = json.load(f)

                automator = GeminiAutomator(
                    cfg,
                    status_callback=self._status_js,
                    log_callback=self._log_js
                )

                if self.window:
                    self.window.evaluate_js("window.setLoginState('checking')")

                # 優先使用極速 AppleScript 檢測現有 Chrome
                st = automator.check_login_status_applescript_fast()
                if st in ["logged_in", "chrome_running"]:
                    self.is_logged_in = True
                    if st == "logged_in":
                        self._log_js("✅ 成功對接 Chrome！Gemini 對話視窗已就緒。")
                    else:
                        self._log_js("✅ 成功對接 Google Chrome 瀏覽器！準備就緒。")
                    self._status_js("準備就緒 (Google 帳號已連線)", 1.0)
                    if self.window:
                        self.window.evaluate_js("window.setLoginState('logged_in')")
                else:
                    self.is_logged_in = False
                    self._log_js("ℹ️ 未偵測到運行的 Chrome。您可以隨時點擊右上角「點擊登入 Google」進行對接。")
                    self._status_js("未連線 Chrome，點擊右上角可開啟登入", 0.0)
                    if self.window:
                        self.window.evaluate_js("window.setLoginState('logged_out')")
            except Exception as e:
                self._log_js(f"檢查登入狀態提示: {str(e)}")
                if self.window:
                    self.window.evaluate_js("window.setLoginState('logged_out')")

        threading.Thread(target=_worker, daemon=True).start()

    def manual_login_google(self):
        """使用者主動點擊登入按鈕引導連線/登入"""
        if self.is_running:
            return {"status": "busy"}

        self.is_running = True
        self.window.evaluate_js("window.setRunningState(true, '開啟 Chrome 登入中...')")

        def _worker():
            try:
                import asyncio
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)

                cfg = {}
                if CONFIG_FILE.exists():
                    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                        cfg = json.load(f)

                automator = GeminiAutomator(
                    cfg,
                    status_callback=self._status_js,
                    log_callback=self._log_js
                )

                self.window.evaluate_js("window.setLoginState('logging_in')")
                self._log_js("🚀 正在開啟/對接 Chrome 瀏覽器...")
                success = automator.launch_browser_for_login(auto_click_signin=True)

                if success or automator.check_login_status_applescript():
                    self.is_logged_in = True
                    self._log_js("🎉 Google 帳號已成功對接！")
                    self._status_js("登入對接成功！可直接生成投影片", 1.0)
                    self.window.evaluate_js("window.setLoginState('logged_in')")
                else:
                    self.is_logged_in = False
                    self._log_js("尚未完成登入對接，您可以再點擊一次登入按鈕。")
                    self.window.evaluate_js("window.setLoginState('logged_out')")
            except Exception as e:
                self._log_js(f"登入對接過程提示: {str(e)}")
                self.window.evaluate_js("window.setLoginState('logged_out')")
            finally:
                self.is_running = False
                self.window.evaluate_js("window.setRunningState(false)")

        threading.Thread(target=_worker, daemon=True).start()
        return {"status": "started"}

    def set_repo(self, url):
        """更新遠端 GitHub Repo URL"""
        if not url:
            return {"success": False, "message": "網址不能為空"}
        url = url.strip()

        # 自動校正誤貼的網頁 tree URL: https://github.com/user/repo/tree/main/folder -> https://github.com/user/repo.git
        tree_match = re.match(r'(https://github\.com/[^/]+/[^/]+)/tree/.*', url)
        if tree_match:
            url = tree_match.group(1) + ".git"

        cfg = {}
        if CONFIG_FILE.exists():
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)

        git = GitHandler(cfg, repo_dir=BASE_DIR)
        git.set_remote_url(url)
        self._log_js(f"已更新 GitHub 遠端倉庫：{url}")
        return {"success": True, "remote_url": url}

    def save_track_settings(self, track_id, gemini_url, prompt_template):
        """儲存特定組別的設定 (Gemini URL 與提示詞範本)"""
        cfg = {}
        if CONFIG_FILE.exists():
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)

        if "tracks" not in cfg:
            cfg["tracks"] = {}
        if track_id not in cfg["tracks"]:
            cfg["tracks"][track_id] = {}

        cfg["tracks"][track_id]["gemini_url"] = gemini_url.strip()
        if prompt_template and prompt_template.strip():
            cfg["tracks"][track_id]["prompt_template"] = prompt_template.strip()

        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)

        self._log_js(f"已更新 {track_id} 組別的 Gemini 網址與提示詞範本。")
        return {"success": True}

    def start_generation(self, track_id, words, custom_filename):
        """啟動特定組別的單字投影片自動生成"""
        if self.is_running:
            return {"status": "busy", "message": "目前有工作正在執行中，請稍候..."}

        if not words or not words.strip():
            return {"status": "error", "message": "請先輸入或載入單字清單！"}

        self.is_running = True
        self.active_track = track_id
        self.window.evaluate_js("window.setRunningState(true, '啟動生成中...')")

        def _worker():
            try:
                cfg = {}
                if CONFIG_FILE.exists():
                    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                        cfg = json.load(f)

                tracks = cfg.get("tracks", {})
                track_info = tracks.get(track_id, {
                    "name": "國中組" if track_id == "junior" else "國小組",
                    "folder": track_id,
                    "gemini_url": "https://gemini.google.com/app",
                    "prompt_template": "請製作單字投影片：\n{words}"
                })

                track_name = track_info.get("name", track_id)
                target_folder = track_info.get("folder", track_id)
                gemini_url = track_info.get("gemini_url", "https://gemini.google.com/app")
                prompt_template = track_info.get("prompt_template", "請製作單字投影片：\n{words}")

                automator = GeminiAutomator(
                    cfg,
                    status_callback=self._status_js,
                    log_callback=self._log_js
                )
                self.current_automator = automator
                git = GitHandler(
                    cfg,
                    repo_dir=BASE_DIR,
                    status_callback=self._status_js,
                    log_callback=self._log_js
                )

                self._log_js(f"🎯 啟動「{track_name}」單字 AI 創意欄位提取流程...")
                self._log_js(f"📁 目標資料夾: {target_folder}/ | 目標 Gemini 網址: {gemini_url}")

                lightweight_prompt, week_title, parsed_words = slide_builder.build_lightweight_prompt(track_id, words)

                expected_keywords = {
                    "vocab_keywords": [p["word"] for p in parsed_words[:5]]
                }

                raw_response = automator.generate_html(
                    lightweight_prompt,
                    target_url=gemini_url,
                    headless=False,
                    timeout_seconds=90,
                    expected_keywords=expected_keywords
                )
                if not raw_response:
                    self._status_js("提取失敗或未能擷取 Gemini 回應", 0.0)
                    self._log_js("❌ 未能成功取得 Gemini 的 AI 創意欄位。")
                    return

                self._log_js("🎉 成功取得 Gemini AI 創意欄位！正在生成 Edge-TTS 真人語音 MP3...")
                filename = custom_filename.strip() if custom_filename else None
                slide_stem = Path(filename).stem if filename else f"vocab_slide_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
                if not filename:
                    filename = f"{slide_stem}.html"

                audio_map = tts_generator.generate_audio_for_slide(
                    parsed_words,
                    base_folder=BASE_DIR / target_folder,
                    slide_stem=slide_stem,
                    log_cb=self._log_js,
                )

                self._log_js("🔧 正在由本機組裝 100% 精準的 HTML 投影片...")

                html = slide_builder.assemble_html(
                    track_id=track_id,
                    week_title=week_title,
                    parsed_words=parsed_words,
                    enrichment_json_str=raw_response,
                    audio_map=audio_map,
                )

                self._log_js(f"🎉 成功組裝 HTML 投影片！總長度 {len(html)} 字元。")
                saved_file = git.save_html(html, filename=filename, folder=target_folder)
                self.latest_html_file = saved_file
                self.pending_file = saved_file
                self.pending_track = track_id
                self.pending_words = words
                self.pending_filename = custom_filename

                # 1. 自動彈出預設瀏覽器開啟投影片
                subprocess.run(["open", str(saved_file)])
                self._log_js(f"🌐 已自動開啟投影片預覽: {saved_file.name}")
                self._log_js("👀 請檢視開啟的預覽畫面，確認無誤後點擊【確定上傳 GitHub】，或點擊【重新生成】。")
                self._status_js("生成完成！請預覽並確認是否上傳 GitHub", 1.0)

                # 2. 通知 UI 呈現待上傳確認列
                safe_name = json.dumps(saved_file.name)
                self.window.evaluate_js(f"window.setPendingConfirmState(true, {safe_name})")

            except Exception as e:
                self._log_js(f"❌ 發生例外錯誤: {str(e)}")
                self._status_js(f"錯誤: {str(e)}", 0.0)
            finally:
                self.is_running = False
                self.window.evaluate_js("window.setRunningState(false)")

        threading.Thread(target=_worker, daemon=True).start()
        return {"status": "started"}

    def confirm_upload_github(self):
        """使用者於預覽確認無誤後，點擊『確定上傳』時觸發推送至 GitHub"""
        if self.is_running:
            return {"status": "busy", "message": "目前有工作正在執行中，請稍候..."}

        target = self.pending_file or self.latest_html_file
        if not target or not target.exists():
            return {"status": "error", "message": "尚未找到待上傳的投影片檔案！"}

        self.is_running = True
        self.window.evaluate_js("window.setRunningState(true, '正在同步至 GitHub...')")

        def _worker():
            try:
                cfg = {}
                if CONFIG_FILE.exists():
                    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                        cfg = json.load(f)

                git = GitHandler(
                    cfg,
                    repo_dir=BASE_DIR,
                    status_callback=self._status_js,
                    log_callback=self._log_js
                )

                self._log_js(f"📤 收到使用者確定指令！開始同步上傳 {target.name} 至 GitHub...")
                target_track = self.pending_track
                target_words = self.pending_words
                target_filename = self.pending_filename
                success = git.commit_and_push(target, track=target_track)

                if success:
                    self.pending_file = None
                    self.window.evaluate_js("window.setPendingConfirmState(false)")
                    self._status_js("🎉 成功上傳 GitHub！", 1.0)
                    self._log_js(f"✅ 投影片 {target.name} 已成功 Commit 並 Push 至 GitHub！")
                    # 自動在 progress.json 標記該投影片已確認完成
                    try:
                        m_j = re.search(r'w0*(\d+)d(\d+)', target.stem, re.IGNORECASE)
                        m_e = re.search(r'ew0*(\d+)', target.stem, re.IGNORECASE)
                        if target_track == "junior" and m_j:
                            progress_tracker.set_item_status("junior", int(m_j.group(1)), f"d{int(m_j.group(2))}_slide", "confirmed")
                        elif target_track == "elem" and m_e:
                            progress_tracker.set_item_status("elem", int(m_e.group(1)), "slide", "confirmed")
                        self.window.evaluate_js("window.refreshWeekProgress && window.refreshWeekProgress()")
                    except Exception:
                        pass
                    if target_track == "junior":
                        quiz_fn = quiz_builder.get_quiz_filename(target_words, target_filename or target.name)
                        safe_quiz_fn = json.dumps(quiz_fn)
                        self.window.evaluate_js(f"window.showQuizPromptModal({safe_quiz_fn})")
                else:
                    self._status_js("推送至 GitHub 失敗，可稍後重試", 1.0)
            except Exception as e:
                self._log_js(f"❌ 上傳 GitHub 時發生錯誤: {str(e)}")
                self._status_js(f"上傳錯誤: {str(e)}", 0.0)
            finally:
                self.is_running = False
                self.window.evaluate_js("window.setRunningState(false)")

        threading.Thread(target=_worker, daemon=True).start()
        return {"status": "started"}

    def generate_blooket_quiz(self, custom_words=None):
        """透過 Gemini 開啟新對話，生成國中版 50 題 Blooket 考題 CSV"""
        if self.is_running:
            return {"status": "busy", "message": "目前有工作正在執行中，請稍候..."}

        words = custom_words if (custom_words and custom_words.strip()) else self.pending_words
        if not words or not words.strip():
            sample_file = BASE_DIR / "words_junior.txt"
            if sample_file.exists():
                words = sample_file.read_text(encoding="utf-8").strip()

        if not words or not words.strip():
            self._log_js("❌ 未提供任何單字資料，無法生成考題！")
            return {"status": "error", "message": "未提供單字資料"}

        quiz_filename = quiz_builder.get_quiz_filename(words, self.pending_filename)
        prompt, parsed_words = quiz_builder.build_blooket_quiz_prompt(words, filename=quiz_filename)

        if not parsed_words:
            self._log_js("❌ 無法解析單字資料，請確認格式！")
            return {"status": "error", "message": "無法解析單字資料"}

        self.is_running = True
        self.window.evaluate_js("window.setRunningState(true, '正在生成 Blooket 考題 CSV...')")
        self._log_js(f"📝 開始生成 Blooket 考題 CSV ({quiz_filename})...")
        self._log_js(f"💡 將透過 Gemini 新對話視窗獨立生成，不影響既有投影片設定。")
        self._status_js("正在連線 Gemini 新對話生成考題...", 0.1)

        def _worker():
            try:
                cfg = {}
                if CONFIG_FILE.exists():
                    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                        cfg = json.load(f)

                automator = GeminiAutomator(
                    cfg,
                    status_callback=self._status_js,
                    log_callback=self._log_js
                )
                self.current_automator = automator

                expected_keywords = {
                    "vocab_keywords": [p["word"] for p in parsed_words[:5]]
                }

                raw_csv = automator.generate_csv(
                    prompt,
                    timeout_seconds=300,
                    expected_keywords=expected_keywords
                )

                if not raw_csv:
                    self._status_js("考題生成失敗或未能擷取回應", 0.0)
                    self._log_js("❌ 未能成功取得 Gemini 的考題 CSV 回應。")
                    return

                cleaned_csv = quiz_builder.clean_blooket_csv(raw_csv)
                if not cleaned_csv:
                    self._status_js("考題內容驗證失敗", 0.0)
                    self._log_js("❌ 擷取到的內容非有效 Blooket 考題表格格式。")
                    return
                
                quiz_dir = BASE_DIR / "junior" / "quizzes"
                quiz_dir.mkdir(parents=True, exist_ok=True)
                quiz_path = quiz_dir / quiz_filename

                with open(quiz_path, "w", encoding="utf-8-sig") as f:
                    f.write(cleaned_csv)

                self.latest_quiz_file = quiz_path
                report = quiz_builder.validate_blooket_csv(cleaned_csv, expected_count=50, check_no_chinese_options=False)
                m_wd = re.search(r'[Ww]0*(\d+)-(\d+)', quiz_filename)
                w_num = int(m_wd.group(1)) if m_wd else 1
                d_num = int(m_wd.group(2)) if m_wd else 1
                item_key = f"d{d_num}_offline"
                progress_tracker.set_item_status("junior", w_num, item_key, "generated")

                self._log_js(f"🎉 考題 CSV 生成成功：{quiz_filename}（{report['summary']}），已儲存至：junior/quizzes/{quiz_filename}")
                self._status_js("考題 CSV 生成完成！", 1.0)

                payload = json.dumps({
                    "filename": quiz_filename,
                    "summary": report["summary"],
                    "track": "junior",
                    "week": w_num,
                    "item_key": item_key,
                    "folder": "junior/quizzes/",
                })
                self.window.evaluate_js(f"window.setQuizCompleteState(true, {payload})")
                self.window.evaluate_js("window.refreshWeekProgress && window.refreshWeekProgress()")

            except Exception as e:
                self._log_js(f"❌ 生成考題時發生錯誤: {str(e)}")
                self._status_js(f"考題生成錯誤: {str(e)}", 0.0)
            finally:
                self.is_running = False
                self.window.evaluate_js("window.setRunningState(false)")

        threading.Thread(target=_worker, daemon=True).start()
        return {"status": "started", "filename": quiz_filename}

    def open_latest_quiz(self):
        """開啟最近生成的考題 CSV 檔案"""
        target = self.latest_quiz_file
        if not target or not target.exists():
            quiz_dir = BASE_DIR / "junior" / "quizzes"
            if quiz_dir.exists():
                csvs = list(quiz_dir.glob("*.csv"))
                if csvs:
                    csvs.sort(key=lambda x: x.stat().st_mtime, reverse=True)
                    target = csvs[0]

        if target and target.exists():
            subprocess.run(["open", str(target)])
            self._log_js(f"📄 已開啟考題檔案: {target.name}")
            return {"success": True, "file": str(target)}
        else:
            self._log_js("⚠️ 尚未找到已生成的考題檔案。")
            return {"success": False, "message": "尚未生成任何考題檔案"}

    def open_quizzes_folder(self, track_id=None):
        """在 Finder 中開啟考題目錄 junior/quizzes/ 或 elem/quizzes/"""
        tr = track_id or self.active_track or "junior"
        folder = "elem" if tr == "elem" else "junior"
        quiz_dir = BASE_DIR / folder / "quizzes"
        quiz_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(["open", str(quiz_dir)])
        self._log_js(f"📂 已在 Finder 開啟考題資料夾: {folder}/quizzes/")
        return {"success": True}

    def get_sheet_weeks(self, track_id="junior", force_refresh=False):
        """從 Google Sheet 讀取可用週次清單並附帶目前最新進度"""
        try:
            weeks = sheet_loader.list_weeks(track_id, force_refresh=bool(force_refresh))
            summary = progress_tracker.get_summary_status(track_id, max_week=max(weeks) if weeks else 20)
            return {"ok": True, "weeks": weeks, "latest_week": summary["latest_week"], "progress": summary["progress"]}
        except Exception as e:
            self._log_js(f"⚠️ 讀取 Google Sheet 失敗: {e}")
            weeks = list(range(1, 21))
            summary = progress_tracker.get_summary_status(track_id, max_week=20)
            return {"ok": False, "error": str(e), "weeks": weeks, "latest_week": summary["latest_week"], "progress": summary["progress"]}

    def get_week_progress(self, track_id="junior", week_num=1):
        return progress_tracker.get_week_progress(track_id, int(week_num))

    def confirm_progress_item(self, track_id, week_num, item_key, status="confirmed"):
        prog = progress_tracker.set_item_status(track_id, int(week_num), item_key, status)
        self._log_js(f"✅ 已標記進度 [{track_id} W{int(week_num):02d} · {item_key}] → {status}")
        return prog

    def load_from_sheet(self, track_id, week_num, day_num=None, mode="daily", start_date_str=None):
        """從 Google Sheet 自動載入指定週次/天數的單字資料（支援自訂該週起始日期）"""
        try:
            w = int(week_num)
            if track_id == "junior":
                if mode == "live":
                    res = sheet_loader.load_junior_week(w)
                    self._log_js(f"📥 已從 Google Sheet 載入國中組 W{w:02d} 整週總複習共 {res['count']} 個單字！")
                else:
                    d = int(day_num or 1)
                    res = sheet_loader.load_junior_day(w, d, start_date_str=start_date_str)
                    self._log_js(f"📥 已從 Google Sheet 載入國中組 W{w:02d}-D{d} 共 {res['count']} 個單字！")
            else:
                res = sheet_loader.load_elem_week(w, start_date_str=start_date_str)
                self._log_js(f"📥 已從 Google Sheet 載入國小組 EW{w:02d} 共 {res['count']} 個單字！")
            return {"ok": True, **res}
        except Exception as e:
            self._log_js(f"❌ 載入 Google Sheet 單字失敗: {e}")
            return {"ok": False, "error": str(e)}

    def generate_quiz_by_mode(self, track_id, mode, week_num, day_num=None, custom_words=None):
        """
        統一生成 4 種 Blooket CSV 考題：
          - junior + daily: WXX-Y.csv (50 題，Gemini)
          - junior + live:  JWXXT.csv (50 題，Gemini，自動載入整週 50 字)
          - elem + daily:   EWXX.csv  (60 題，本機秒產！)
          - elem + live:    EWXXT.csv (20 題，Gemini)
        """
        if self.is_running:
            return {"status": "busy", "message": "目前有工作正在執行中，請稍候..."}

        w = int(week_num)
        d = int(day_num) if day_num else 1
        words = (custom_words or "").strip()

        # 若未提供文字或為國中連線總複習，自動從 Google Sheet 抓取
        if not words or (track_id == "junior" and mode == "live"):
            loaded = self.load_from_sheet(track_id, w, d, mode=mode)
            if loaded.get("ok") and loaded.get("text"):
                words = loaded["text"]

        if not words:
            return {"status": "error", "message": "找不到可用單字資料，請先從總表載入或貼上單字。"}

        # 決定檔名、目錄、進度 key 與預期題數
        if track_id == "junior" and mode == "live":
            quiz_filename = f"JW{w:02d}T.csv"
            quiz_dir = BASE_DIR / "junior" / "quizzes"
            item_key = "live_quiz"
            expected_q = 50
            min_lines = 45
            check_no_cn = True
        elif track_id == "junior":
            quiz_filename = f"W{w:02d}-{d}.csv"
            quiz_dir = BASE_DIR / "junior" / "quizzes"
            item_key = f"d{d}_offline"
            expected_q = 50
            min_lines = 45
            check_no_cn = False
        elif track_id == "elem" and mode == "daily":
            quiz_filename = f"EW{w:02d}.csv"
            quiz_dir = BASE_DIR / "elem" / "quizzes"
            item_key = "offline_quiz"
            expected_q = 60
            min_lines = 55
            check_no_cn = False
        else:
            quiz_filename = f"EW{w:02d}T.csv"
            quiz_dir = BASE_DIR / "elem" / "quizzes"
            item_key = "live_quiz"
            expected_q = 20
            min_lines = 18
            check_no_cn = True

        # 國小平日離線考題 (60 題)：本機演算法瞬間產出，不需等 Gemini！
        if track_id == "elem" and mode == "daily":
            cleaned_csv, parsed_words = quiz_builder.generate_elem_offline_csv(words)
            if not cleaned_csv:
                return {"status": "error", "message": "單字解析失敗，請確認格式。"}
            quiz_dir.mkdir(parents=True, exist_ok=True)
            quiz_path = quiz_dir / quiz_filename
            quiz_path.write_text(cleaned_csv, encoding="utf-8-sig")
            self.latest_quiz_file = quiz_path
            report = quiz_builder.validate_blooket_csv(cleaned_csv, expected_count=len(parsed_words) * 3, check_no_chinese_options=False)
            progress_tracker.set_item_status("elem", w, item_key, "generated")
            self._log_js(f"⚡ 國小組平日離線考題即時生成完成：{quiz_filename}（{report['summary']}）")
            self._status_js(f"考題 {quiz_filename} 生成完成！", 1.0)
            payload = json.dumps({
                "filename": quiz_filename,
                "summary": report["summary"],
                "track": track_id,
                "week": w,
                "item_key": item_key,
                "folder": f"{quiz_dir.parent.name}/quizzes/",
            })
            self.window.evaluate_js(f"window.setQuizCompleteState(true, {payload})")
            self.window.evaluate_js("window.refreshWeekProgress && window.refreshWeekProgress()")
            return {"status": "done", "filename": quiz_filename}

        # 其餘 3 種模式透過 Gemini 新對話生成
        if track_id == "junior" and mode == "live":
            prompt, parsed_words = quiz_builder.build_junior_live_quiz_prompt(words, filename=quiz_filename)
        elif track_id == "junior":
            prompt, parsed_words = quiz_builder.build_blooket_quiz_prompt(words, filename=quiz_filename)
        else:
            prompt, parsed_words = quiz_builder.build_elem_live_quiz_prompt(words, filename=quiz_filename)

        if not parsed_words:
            return {"status": "error", "message": "單字格式解析失敗，請確認至少包含一組單字。"}

        self.is_running = True
        self.window.evaluate_js(f"window.setRunningState(true, '正在生成 {quiz_filename}...')")
        self._log_js(f"📝 開始透過 Gemini 生成考題 CSV：{quiz_filename}（共 {len(parsed_words)} 個單字）...")

        def _worker():
            try:
                cfg = {}
                if CONFIG_FILE.exists():
                    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                        cfg = json.load(f)

                automator = GeminiAutomator(
                    cfg,
                    status_callback=self._status_js,
                    log_callback=self._log_js
                )
                self.current_automator = automator

                expected_keywords = {
                    "vocab_keywords": [p["word"] for p in parsed_words[:5]]
                }

                raw_csv = automator.generate_csv(
                    prompt,
                    timeout_seconds=300,
                    expected_keywords=expected_keywords,
                    min_csv_lines=min_lines
                )

                if not raw_csv:
                    self._status_js("考題生成失敗或未能擷取回應", 0.0)
                    self._log_js("❌ 未能成功取得 Gemini 的考題 CSV 回應。")
                    return

                cleaned_csv = quiz_builder.clean_blooket_csv(raw_csv)
                if not cleaned_csv:
                    self._status_js("考題內容驗證失敗", 0.0)
                    self._log_js("❌ 擷取到的內容非有效 Blooket 考題表格格式。")
                    return

                quiz_dir.mkdir(parents=True, exist_ok=True)
                quiz_path = quiz_dir / quiz_filename
                quiz_path.write_text(cleaned_csv, encoding="utf-8-sig")

                self.latest_quiz_file = quiz_path
                report = quiz_builder.validate_blooket_csv(
                    cleaned_csv,
                    expected_count=expected_q,
                    check_no_chinese_options=check_no_cn,
                )
                progress_tracker.set_item_status(track_id, w, item_key, "generated")
                self._log_js(f"🎉 考題 CSV 生成成功：{quiz_filename}（{report['summary']}），已存至 {quiz_dir.parent.name}/quizzes/{quiz_filename}")
                self._status_js(f"考題 {quiz_filename} 生成完成！", 1.0)

                payload = json.dumps({
                    "filename": quiz_filename,
                    "summary": report["summary"],
                    "track": track_id,
                    "week": w,
                    "item_key": item_key,
                    "folder": f"{quiz_dir.parent.name}/quizzes/",
                })
                self.window.evaluate_js(f"window.setQuizCompleteState(true, {payload})")
                self.window.evaluate_js("window.refreshWeekProgress && window.refreshWeekProgress()")
            except Exception as e:
                self._log_js(f"❌ 生成考題時發生錯誤: {str(e)}")
                self._status_js(f"考題生成錯誤: {str(e)}", 0.0)
            finally:
                self.is_running = False
                self.window.evaluate_js("window.setRunningState(false)")

        threading.Thread(target=_worker, daemon=True).start()
        return {"status": "started", "filename": quiz_filename}

    def regenerate_current(self, custom_track=None, custom_words=None, custom_filename=None):
        """使用者點擊『重新生成』時，放棄當前產出並重新啟動生成（優先採用前端最新修改的文字與檔名）"""
        if self.is_running:
            return {"status": "busy", "message": "目前有工作正在執行中，請稍候..."}

        self.window.evaluate_js("window.setPendingConfirmState(false)")
        self._log_js("🔄 使用者選擇重新生成，正在重新觸發自動生成流程...")
        track = custom_track or self.pending_track or self.active_track
        words = custom_words if (custom_words and custom_words.strip()) else self.pending_words
        fn = custom_filename if (custom_filename and custom_filename.strip()) else self.pending_filename
        return self.start_generation(track, words, fn)

    def cancel_pending_upload(self):
        """取消待上傳狀態並強制結束流程（保留本地生成的投影片，不上傳 GitHub）"""
        target_name = self.pending_file.name if self.pending_file else "投影片"
        self.pending_file = None
        if self.window:
            self.window.evaluate_js("window.setPendingConfirmState(false)")
        self._status_js("已強制結束（保留本地，未上傳 GitHub）", 1.0)
        self._log_js(f"🛑 已強制結束流程：已保留本地 {target_name}，未上傳至 GitHub。")
        return {"status": "ok"}

    def preview_latest(self):
        """開啟最近生成的 HTML 檔進行預覽"""
        target = self.latest_html_file
        if not target or not target.exists():
            # 優先搜尋當前組別目錄下的最新 html
            folder = self.active_track
            sub_dir = BASE_DIR / folder
            html_files = []
            if sub_dir.exists():
                html_files = list(sub_dir.glob("*.html"))
            if not html_files:
                html_files = list(BASE_DIR.glob("**/*.html"))
            
            if html_files:
                html_files.sort(key=lambda x: x.stat().st_mtime, reverse=True)
                target = html_files[0]

        if target and target.exists():
            subprocess.run(["open", str(target)])
            self._log_js(f"🌐 已在預設瀏覽器開啟投影片預覽: {target.name}")
            return {"success": True, "file": str(target)}
        else:
            self._log_js("⚠️ 尚未找到已生成的投影片檔案。")
            return {"success": False, "message": "尚未生成任何投影片檔案"}

    def open_slides_folder(self):
        """在 Finder 中開啟當前組別的投影片資料夾"""
        target_dir = BASE_DIR / self.active_track
        target_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(["open", str(target_dir)])
        self._log_js(f"📂 已在 Finder 開啟資料夾: {target_dir.name}/")
        return {"success": True}

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-TW">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>單字投影片自動生成器</title>
  <style>
    :root {
      --bg: #0f172a;
      --card-bg: #1e293b;
      --card-border: #334155;
      --text: #f8fafc;
      --text-muted: #94a3b8;
      --primary-junior: #0284c7;
      --primary-elem: #ea580c;
      --success: #10b981;
      --warning: #f59e0b;
      --danger: #ef4444;
    }

    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans TC", sans-serif;
      background-color: var(--bg);
      color: var(--text);
      display: flex;
      flex-direction: column;
      height: 100vh;
      overflow: hidden;
      user-select: none;
    }

    header {
      background-color: var(--card-bg);
      border-bottom: 1px solid var(--card-border);
      padding: 12px 20px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-shrink: 0;
    }

    .header-title-group {
      display: flex;
      align-items: center;
      gap: 12px;
    }

    h1 {
      font-size: 1.15rem;
      font-weight: 700;
      letter-spacing: 0.5px;
      display: flex;
      align-items: center;
      gap: 8px;
    }

    .version-tag {
      font-size: 0.75rem;
      font-weight: 600;
      background-color: rgba(2, 132, 199, 0.2);
      color: #38bdf8;
      border: 1px solid rgba(56, 189, 248, 0.4);
      padding: 2px 8px;
      border-radius: 9999px;
    }

    .badge {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 4px 12px;
      border-radius: 9999px;
      font-size: 0.8rem;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.2s;
    }

    .badge.connected { background: rgba(16, 185, 129, 0.15); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.4); }
    .badge.disconnected { background: rgba(239, 68, 68, 0.15); color: #f87171; border: 1px solid rgba(239, 68, 68, 0.4); }
    .badge.checking { background: rgba(245, 158, 11, 0.15); color: #fbbf24; border: 1px solid rgba(245, 158, 11, 0.4); }

    /* 組別切換 Segment Control */
    .track-switcher {
      display: flex;
      background: #090d16;
      padding: 4px;
      border-radius: 12px;
      border: 1px solid var(--card-border);
      margin: 12px 20px 4px 20px;
      gap: 6px;
    }

    .track-btn {
      flex: 1;
      padding: 10px 16px;
      font-size: 0.95rem;
      font-weight: 700;
      border-radius: 8px;
      border: none;
      background: transparent;
      color: var(--text-muted);
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 8px;
      transition: all 0.2s;
    }

    .track-btn.active.track-junior {
      background: linear-gradient(135deg, #0284c7, #0369a1);
      color: #fff;
      box-shadow: 0 2px 8px rgba(2, 132, 199, 0.4);
    }

    .track-btn.active.track-elem {
      background: linear-gradient(135deg, #ea580c, #c2410c);
      color: #fff;
      box-shadow: 0 2px 8px rgba(234, 88, 12, 0.4);
    }

    .track-subinfo {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin: 0 22px 10px 22px;
      font-size: 0.78rem;
      color: var(--text-muted);
    }

    .folder-pill {
      font-family: ui-monospace, monospace;
      font-weight: 600;
      background: rgba(255, 255, 255, 0.08);
      padding: 2px 8px;
      border-radius: 6px;
      color: #38bdf8;
    }

    main {
      flex: 1;
      padding: 0 20px 16px 20px;
      display: grid;
      grid-template-columns: 1.15fr 0.85fr;
      gap: 16px;
      min-height: 0;
    }

    .card {
      background-color: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: 12px;
      display: flex;
      flex-direction: column;
      overflow: hidden;
      min-height: 0;
    }

    .card-header {
      padding: 10px 14px;
      border-bottom: 1px solid var(--card-border);
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 0.85rem;
      font-weight: 600;
    }

    .card-body {
      padding: 14px;
      flex: 1;
      display: flex;
      flex-direction: column;
      gap: 12px;
      overflow-y: auto;
      min-height: 0;
    }

    textarea {
      width: 100%;
      flex: 1;
      background: #0b1120;
      border: 1px solid var(--card-border);
      border-radius: 8px;
      padding: 10px 12px;
      color: var(--text);
      font-family: ui-monospace, monospace;
      font-size: 0.83rem;
      line-height: 1.5;
      resize: none;
      outline: none;
      transition: border 0.2s;
    }
    textarea:focus { border-color: #38bdf8; }

    input[type="text"] {
      width: 100%;
      background: #0b1120;
      border: 1px solid var(--card-border);
      border-radius: 8px;
      padding: 8px 12px;
      color: var(--text);
      font-size: 0.85rem;
      outline: none;
    }
    input[type="text"]:focus { border-color: #38bdf8; }

    .btn {
      padding: 8px 14px;
      border-radius: 8px;
      font-size: 0.85rem;
      font-weight: 600;
      border: none;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      transition: all 0.2s;
    }
    .btn:disabled { opacity: 0.5; cursor: not-allowed; }

    .btn-primary {
      background: linear-gradient(135deg, #0284c7, #0369a1);
      color: white;
      box-shadow: 0 4px 12px rgba(2, 132, 199, 0.3);
    }
    .btn-primary:hover:not(:disabled) { filter: brightness(1.1); transform: translateY(-1px); }

    .btn-elem-theme {
      background: linear-gradient(135deg, #ea580c, #c2410c);
      box-shadow: 0 4px 12px rgba(234, 88, 12, 0.3);
    }

    .btn-secondary {
      background: #334155;
      color: #e2e8f0;
    }
    .btn-secondary:hover:not(:disabled) { background: #475569; }

    .btn-success {
      background: linear-gradient(135deg, #10b981, #059669);
      color: white;
      box-shadow: 0 4px 12px rgba(16, 185, 129, 0.3);
    }
    .btn-success:hover:not(:disabled) { filter: brightness(1.1); transform: translateY(-1px); }

    .btn-warning {
      background: linear-gradient(135deg, #f59e0b, #d97706);
      color: white;
      box-shadow: 0 4px 12px rgba(245, 158, 11, 0.3);
    }
    .btn-warning:hover:not(:disabled) { filter: brightness(1.1); transform: translateY(-1px); }

    .btn-danger {
      background: linear-gradient(135deg, #ef4444, #b91c1c);
      color: white;
      box-shadow: 0 4px 12px rgba(239, 68, 68, 0.3);
    }
    .btn-danger:hover:not(:disabled) { filter: brightness(1.1); transform: translateY(-1px); }

    .pending-banner {
      background: rgba(6, 78, 59, 0.65);
      border: 1.5px solid #10b981;
      border-radius: 10px;
      padding: 12px 14px;
      margin-top: 10px;
      display: flex;
      flex-direction: column;
      gap: 10px;
      animation: fadeIn 0.3s ease;
    }

    .btn-outline {
      background: transparent;
      border: 1px solid var(--card-border);
      color: var(--text-muted);
    }
    .btn-outline:hover:not(:disabled) { background: rgba(255, 255, 255, 0.05); color: var(--text); }

    .btn-large {
      padding: 13px;
      font-size: 1rem;
      font-weight: 700;
      letter-spacing: 0.5px;
    }

    .log-container {
      background: #0b1120;
      border: 1px solid var(--card-border);
      border-radius: 8px;
      flex: 1;
      padding: 10px;
      font-family: ui-monospace, monospace;
      font-size: 0.78rem;
      line-height: 1.45;
      color: #cbd5e1;
      overflow-y: auto;
      min-height: 0;
      word-break: break-all;
    }
    .log-line { margin-bottom: 4px; }

    .progress-bar-bg {
      height: 8px;
      background: #0b1120;
      border-radius: 9999px;
      overflow: hidden;
      margin-top: 6px;
    }
    .progress-bar-fill {
      height: 100%;
      width: 0%;
      background: linear-gradient(90deg, #38bdf8, #818cf8);
      border-radius: 9999px;
      transition: width 0.3s ease;
    }

    .status-text {
      font-size: 0.8rem;
      color: var(--text-muted);
      margin-top: 4px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .bottom-bar {
      display: flex;
      gap: 10px;
      margin-top: auto;
    }

    /* 設定彈窗 */
    .modal-overlay {
      position: fixed;
      top: 0; left: 0; right: 0; bottom: 0;
      background: rgba(0, 0, 0, 0.7);
      backdrop-filter: blur(4px);
      display: none;
      justify-content: center;
      align-items: center;
      z-index: 1000;
    }
    .modal {
      background: var(--card-bg);
      border: 1px solid var(--card-border);
      border-radius: 12px;
      width: 90%;
      max-width: 600px;
      max-height: 85vh;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }
    .modal-header {
      padding: 14px 18px;
      border-bottom: 1px solid var(--card-border);
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-weight: 700;
    }
    .modal-body {
      padding: 16px 18px;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 14px;
      font-size: 0.85rem;
    }
    .modal-footer {
      padding: 12px 18px;
      border-top: 1px solid var(--card-border);
      display: flex;
      justify-content: flex-end;
      gap: 10px;
    }
  </style>
</head>
<body>

  <header>
    <div class="header-title-group">
      <h1>✨ 單字投影片自動生成器</h1>
      <span class="version-tag" id="appVersion">v1.0.0</span>
    </div>
    <div style="display: flex; align-items: center; gap: 10px;">
      <span class="badge checking" id="loginBadge" onclick="onLoginBadgeClick()">檢查登入中...</span>
      <button class="btn btn-outline" onclick="openSettingsModal()" title="進階設定">⚙️ 設定</button>
    </div>
  </header>

  <!-- 雙組別切換區 -->
  <div class="track-switcher">
    <button class="track-btn active track-junior" id="btnTrackJunior" onclick="switchTrack('junior')">
      🎓 國中組 (Junior)
    </button>
    <button class="track-btn track-elem" id="btnTrackElem" onclick="switchTrack('elem')">
      🎒 國小組 (Elementary)
    </button>
  </div>

  <div class="track-subinfo">
    <div>
      當前輸出目錄：<span class="folder-pill" id="currentFolderPill">junior/</span>
      <span style="margin-left: 8px;" id="currentGeminiUrlBadge">連線：國中組專屬對話</span>
    </div>
    <div id="filenameHint">格式建議：2026_w03d5 (依星期自動命名)</div>
  </div>

  <!-- Google Sheet 週次選擇與每週進度看板 -->
  <div id="weekProgressBar" style="margin: 0 24px 12px 24px; padding: 10px 14px; background: rgba(15, 23, 42, 0.72); border: 1px solid rgba(56, 189, 248, 0.28); border-radius: 12px; display: flex; flex-wrap: wrap; align-items: center; gap: 10px; font-size: 0.78rem;">
    <div style="display: flex; align-items: center; gap: 6px;">
      <span style="font-weight: 700; color: #38bdf8;">📊 總表週次：</span>
      <select id="weekSelector" onchange="onWeekChanged()" style="background: #1e293b; color: #f8fafc; border: 1px solid #475569; border-radius: 6px; padding: 4px 8px; font-weight: 700; font-size: 0.8rem;">
        <option value="15">W15</option>
      </select>
      <span style="font-weight: 600; color: #94a3b8; margin-left: 4px;">起始日期：</span>
      <input type="text" id="startDateInput" placeholder="YYYY/MM/DD" onchange="onStartDateChanged()" style="width: 105px; background: #1e293b; color: #f8fafc; border: 1px solid #475569; border-radius: 6px; padding: 4px 8px; font-size: 0.78rem; font-family: monospace;" title="填入該週第 1 天日期（例如 2027/01/04），系統將自動推算 D1~D5 或 7 天區間">
      <button class="btn btn-outline" onclick="loadSheetWeeks(true)" style="padding: 3px 8px; font-size: 0.72rem;" title="重新從 Google Sheet 同步">🔄 同步</button>
    </div>
    <div id="weekChecklistItems" style="display: flex; flex-wrap: wrap; align-items: center; gap: 6px; flex: 1;"></div>
  </div>

  <main>
    <!-- 左側控制與編輯區 -->
    <div class="card">
      <div class="card-header">
        <span id="editorTitle">📝 國中組單字資料填寫區</span>
        <div style="display: flex; gap: 6px;">
          <button class="btn btn-outline" id="btnGenerateQuiz" onclick="onStartGenerateQuiz()" style="padding: 4px 10px; font-size: 0.75rem; color: #38bdf8; border-color: rgba(56, 189, 248, 0.4);" title="透過 Gemini 新對話生成 50 題 Blooket 考題 CSV">📝 生成 Blooket 考題</button>
          <button class="btn btn-outline" onclick="onLoadSample()" style="padding: 4px 8px; font-size: 0.75rem;">📋 載入範例</button>
          <button class="btn btn-outline" onclick="onClearWords()" style="padding: 4px 8px; font-size: 0.75rem;">🗑️ 清空</button>
        </div>
      </div>
      <div class="card-body">
        <textarea id="wordsInput" placeholder="在此貼入單字清單資料..."></textarea>

        <div>
          <label style="font-size: 0.8rem; font-weight: 600; color: var(--text-muted); display: block; margin-bottom: 4px;">自訂 HTML 檔名 (不含副檔名)：</label>
          <input type="text" id="filenameInput" placeholder="例如：2026_w03d5 (系統會根據日期自動建議)">
        </div>

        <div style="display: flex; gap: 8px;">
          <button class="btn btn-primary btn-large" id="generateBtn" onclick="onStartGenerate()" style="flex: 1;">
            🚀 開始自動生成單字投影片
          </button>
          <button class="btn btn-danger" id="stopBtn" onclick="onStopGenerate()" style="display: none; padding: 0 16px; font-weight: 700;">
            🛑 強制停止
          </button>
        </div>
      </div>
    </div>

    <!-- 右側日誌與進度監控區 -->
    <div class="card">
      <div class="card-header">
        <span>🖥️ 即時生成進度與 Log 監控</span>
        <span style="font-size: 0.75rem; color: var(--text-muted);" id="statusIndicator">閒置就緒</span>
      </div>
      <div class="card-body">
        <div>
          <div class="progress-bar-bg">
            <div class="progress-bar-fill" id="progressBar"></div>
          </div>
          <div class="status-text" id="statusText">等待指令...</div>
        </div>

        <!-- 待確認上傳與重新生成動作區 -->
        <div id="pendingConfirmBanner" class="pending-banner" style="display: none;">
          <div style="display: flex; align-items: center; justify-content: space-between;">
            <div style="font-weight: 700; font-size: 0.88rem; color: #6ee7b7; display: flex; align-items: center; gap: 6px;">
              <span>🎉 投影片已生成並開啟預覽：</span>
              <span id="pendingFilenameText" style="color: #38bdf8; font-family: monospace;">--</span>
            </div>
          </div>
          <div style="font-size: 0.78rem; color: #cbd5e1;">請在瀏覽器中確認排版無誤。不需上傳請點【強制結束 (不上傳)】，確定無誤請點【確定上傳 GitHub】。</div>
          <div style="display: flex; gap: 8px; flex-wrap: wrap;">
            <button class="btn btn-secondary" onclick="onPreviewLatest()" style="padding: 6px 10px; font-size: 0.78rem;">
              🌐 再次開啟預覽
            </button>
            <button class="btn btn-warning" onclick="onRegenerate()" style="padding: 6px 10px; font-size: 0.78rem; font-weight: 700;">
              🔄 重新生成
            </button>
            <button class="btn btn-danger" onclick="onCancelPendingUpload()" style="padding: 6px 12px; font-size: 0.82rem; font-weight: 700;">
              🛑 強制結束 (不上傳)
            </button>
            <button class="btn btn-success" onclick="onConfirmUpload()" style="padding: 6px 14px; font-size: 0.82rem; font-weight: 700; flex: 1;">
              ☁️ 確定上傳 GitHub
            </button>
          </div>
        </div>

        <!-- 考題生成完成通知橫幅 -->
        <div id="quizCompleteBanner" class="pending-banner" style="display: none; background: rgba(30, 58, 138, 0.6); border-color: #3b82f6;">
          <div style="display: flex; align-items: center; justify-content: space-between;">
            <div style="font-weight: 700; font-size: 0.88rem; color: #93c5fd; display: flex; align-items: center; gap: 6px;">
              <span>📝 Blooket 考題已生成：</span>
              <span id="quizFilenameText" style="color: #67e8f9; font-family: monospace;">--</span>
            </div>
            <button class="btn btn-outline" onclick="setQuizCompleteState(false)" style="padding: 2px 6px; font-size: 0.7rem;">✕</button>
          </div>
          <div id="quizSummaryText" style="font-size: 0.78rem; color: #cbd5e1;">Blooket Import Template CSV 已存檔，請開啟確認內容無誤後按下確認。</div>
          <div style="display: flex; gap: 8px;">
            <button class="btn btn-secondary" onclick="onOpenLatestQuiz()" style="padding: 6px 10px; font-size: 0.78rem; flex: 1;">
              📄 開啟考題 CSV
            </button>
            <button class="btn btn-secondary" onclick="onOpenQuizzesFolder()" style="padding: 6px 10px; font-size: 0.78rem;">
              📂 考題夾
            </button>
            <button class="btn btn-success" id="btnConfirmQuizOk" onclick="onConfirmQuizOk()" style="padding: 6px 12px; font-size: 0.78rem; font-weight: 700; flex: 1;">
              ✅ 確認考題無誤
            </button>
          </div>
        </div>

        <div class="log-container" id="logContainer">
          <div class="log-line" style="color: #64748b;">[系統] 應用程式已初始化，等待作業...</div>
        </div>

        <div class="bottom-bar">
          <button class="btn btn-secondary" onclick="onPreviewLatest()" style="flex: 1;">
            🌐 預覽最新投影片
          </button>
          <button class="btn btn-secondary" onclick="onOpenFolder()" style="flex: 1;">
            📂 開啟存放資料夾
          </button>
          <button class="btn btn-secondary" id="btnBottomQuizzes" onclick="onOpenQuizzesFolder()" style="flex: 1; display: none;">
            📝 開啟考題夾
          </button>
        </div>
      </div>
    </div>
  </main>

  <!-- 設定彈窗 -->
  <div class="modal-overlay" id="settingsModal">
    <div class="modal">
      <div class="modal-header">
        <span>⚙️ 應用程式詳細設定</span>
        <button class="btn btn-outline" onclick="closeSettingsModal()" style="padding: 2px 8px;">✕</button>
      </div>
      <div class="modal-body">
        <div>
          <label style="font-weight: 700; display: block; margin-bottom: 4px;">GitHub 遠端倉庫 URL：</label>
          <input type="text" id="settingRepoUrl" placeholder="https://ghp_xxx@github.com/user/repo.git">
          <small style="color: var(--text-muted); display: block; margin-top: 4px;">已包含 Token 授權，生成後將直接自動推送。</small>
        </div>

        <hr style="border: 0; border-top: 1px solid var(--card-border);">

        <div>
          <label style="font-weight: 700; display: block; margin-bottom: 4px;">🎓 國中組 Gemini 對話網址：</label>
          <input type="text" id="settingJuniorUrl">
        </div>

        <div>
          <label style="font-weight: 700; display: block; margin-bottom: 4px;">🎒 國小組 Gemini 對話網址：</label>
          <input type="text" id="settingElemUrl">
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn btn-secondary" onclick="closeSettingsModal()">取消</button>
        <button class="btn btn-primary" onclick="saveSettings()">儲存變更</button>
      </div>
    </div>
  </div>

  <!-- 考題生成詢問彈窗 (上傳 GitHub 後彈出) -->
  <div class="modal-overlay" id="quizPromptModal">
    <div class="modal" style="max-width: 480px;">
      <div class="modal-header">
        <span>📝 國中組考題生成確認</span>
        <button class="btn btn-outline" onclick="closeQuizPromptModal()" style="padding: 2px 8px;">✕</button>
      </div>
      <div class="modal-body" style="gap: 12px;">
        <div style="font-size: 0.95rem; font-weight: 600; color: #f8fafc;">
          🎉 投影片已成功推送至 GitHub！
        </div>
        <div style="color: var(--text-muted); line-height: 1.5;">
          是否要立即開啟 <b style="color: #38bdf8;">Gemini 新對話</b> 為這批單字生成 50 題 Blooket 考題 CSV？
        </div>
        <div style="background: #0b1120; border: 1px solid var(--card-border); border-radius: 8px; padding: 10px; font-size: 0.82rem; font-family: monospace; color: #38bdf8;">
          📄 預計儲存路徑：junior/quizzes/<span id="quizModalFilename">WXX-X.csv</span>
        </div>
      </div>
      <div class="modal-footer" style="justify-content: space-between;">
        <button class="btn btn-secondary" onclick="closeQuizPromptModal()">稍後再說</button>
        <button class="btn btn-primary" onclick="confirmGenerateQuizFromModal()">
          📝 立即生成 Blooket 考題 CSV
        </button>
      </div>
    </div>
  </div>

  <script>
    let currentTrack = "junior";
    let tracksData = {};
    let wordsMemory = { junior: "", elem: "" };
    let sampleWords = { junior: "", elem: "" };

    let appInitialized = false;

    window.addEventListener('pywebviewready', initApp);

    window.addEventListener('DOMContentLoaded', () => {
      // 監聽文字輸入以自適應檔名
      const input = document.getElementById('wordsInput');
      if (input) {
        input.addEventListener('input', (e) => {
          wordsMemory[currentTrack] = e.target.value;
          tryAutoFilename(e.target.value);
        });
        if (input.value) {
          tryAutoFilename(input.value);
        }
      }

      initApp();
    });

    async function initApp() {
      if (appInitialized) return;
      if (!window.pywebview || !window.pywebview.api || typeof window.pywebview.api.get_initial_data !== 'function') {
        setTimeout(initApp, 50);
        return;
      }
      appInitialized = true;
      try {
        const data = await window.pywebview.api.get_initial_data();
        if (data && data.version) {
          document.getElementById('appVersion').textContent = 'v' + data.version;
        }

        tracksData = data.tracks || {};
        sampleWords = data.words_data || {};
        currentTrack = data.active_track || "junior";

        // 設定各組別記憶體
        wordsMemory["junior"] = sampleWords["junior"] || "";
        wordsMemory["elem"] = sampleWords["elem"] || "";

        // 設定欄位
        if (data.remote_url) {
          document.getElementById('settingRepoUrl').value = data.remote_url;
        }
        if (tracksData.junior) {
          document.getElementById('settingJuniorUrl').value = tracksData.junior.gemini_url || '';
        }
        if (tracksData.elem) {
          document.getElementById('settingElemUrl').value = tracksData.elem.gemini_url || '';
        }

        // 呈現當前組別
        applyTrackUI(currentTrack);

        // 載入 Google Sheet 週次與進度看板
        loadSheetWeeks(false);

        // 啟動自動登入檢測
        window.pywebview.api.auto_init_login();
      } catch (err) {
        appendLog("[前端錯誤] 初始化失敗: " + err);
        appInitialized = false;
      }
    }

    function switchTrack(trackId) {
      if (trackId === currentTrack) return;
      // 記憶當前文字
      wordsMemory[currentTrack] = document.getElementById('wordsInput').value;
      currentTrack = trackId;

      applyTrackUI(trackId);

      if (window.pywebview) {
        window.pywebview.api.switch_track(trackId);
      }
    }

    function applyTrackUI(trackId) {
      const btnJunior = document.getElementById('btnTrackJunior');
      const btnElem = document.getElementById('btnTrackElem');
      const folderPill = document.getElementById('currentFolderPill');
      const editorTitle = document.getElementById('editorTitle');
      const genBtn = document.getElementById('generateBtn');
      const urlBadge = document.getElementById('currentGeminiUrlBadge');
      const hint = document.getElementById('filenameHint');
      const btnQuiz = document.getElementById('btnGenerateQuiz');
      const btnBottomQuizzes = document.getElementById('btnBottomQuizzes');

      if (trackId === 'junior') {
        btnJunior.className = 'track-btn active track-junior';
        btnElem.className = 'track-btn track-elem';
        folderPill.textContent = 'junior/';
        editorTitle.textContent = '📝 國中組單字資料填寫區';
        genBtn.className = 'btn btn-primary btn-large';
        urlBadge.textContent = '連線：國中組專屬對話';
        hint.textContent = '格式建議：2026_w03d5 (依星期自動命名)';
        if (btnQuiz) btnQuiz.style.display = 'inline-flex';
        if (btnBottomQuizzes) btnBottomQuizzes.style.display = 'inline-flex';
      } else {
        btnJunior.className = 'track-btn track-junior';
        btnElem.className = 'track-btn active track-elem';
        folderPill.textContent = 'elem/';
        editorTitle.textContent = '📝 國小組單字資料填寫區';
        genBtn.className = 'btn btn-primary btn-elem-theme btn-large';
        urlBadge.textContent = '連線：國小組專屬對話';
        hint.textContent = '格式建議：2026_ew02 (依週次自動命名)';
        if (btnQuiz) btnQuiz.style.display = 'none';
        if (btnBottomQuizzes) btnBottomQuizzes.style.display = 'inline-flex';
      }

      // 載入該組別文字
      const text = wordsMemory[trackId] || sampleWords[trackId] || "";
      document.getElementById('wordsInput').value = text;
      tryAutoFilename(text);
      loadSheetWeeks(false);
    }

    let currentWeekNum = 15;
    let currentDayNum = 1;
    let latestQuizMeta = null;

    function statusIcon(st) {
      if (st === 'confirmed') return '✅';
      if (st === 'generated') return '🟡';
      return '⬜';
    }

    async function loadSheetWeeks(forceRefresh) {
      if (!window.pywebview) return;
      try {
        const res = await window.pywebview.api.get_sheet_weeks(currentTrack, !!forceRefresh);
        const sel = document.getElementById('weekSelector');
        if (!sel) return;
        const weeks = (res && res.weeks && res.weeks.length) ? res.weeks : [1,2,3,4,5,6,7,8,9,10,11,12,13,14,15];
        const prevVal = parseInt(sel.value, 10);
        sel.innerHTML = weeks.map(w => `<option value="${w}">W${String(w).padStart(2, '0')}</option>`).join('');
        if (weeks.includes(prevVal) && !forceRefresh) {
          currentWeekNum = prevVal;
        } else if (res && res.latest_week && weeks.includes(res.latest_week)) {
          currentWeekNum = res.latest_week;
        } else {
          currentWeekNum = weeks[0];
        }
        sel.value = String(currentWeekNum);
        syncStartDateInput();
        await refreshWeekProgress();
      } catch (e) {
        appendLog('[總表] 載入週次失敗: ' + e);
      }
    }

    function getSavedStartDate(track, week) {
      try {
        return localStorage.getItem(`vocab_start_date_${track}_w${week}`) || '';
      } catch (e) { return ''; }
    }

    function saveStartDate(track, week, val) {
      try {
        if (val && val.trim()) localStorage.setItem(`vocab_start_date_${track}_w${week}`, val.trim());
        else localStorage.removeItem(`vocab_start_date_${track}_w${week}`);
      } catch (e) {}
    }

    function syncStartDateInput() {
      const inp = document.getElementById('startDateInput');
      if (!inp) return;
      const saved = getSavedStartDate(currentTrack, currentWeekNum);
      if (saved) {
        inp.value = saved;
      } else {
        // 預設以 W01 = 2026/09/07 推算，使用者可隨時覆寫
        const d = new Date(2026, 8, 7 + (currentWeekNum - 1) * 7);
        const y = d.getFullYear();
        const m = String(d.getMonth() + 1).padStart(2, '0');
        const day = String(d.getDate()).padStart(2, '0');
        inp.value = `${y}/${m}/${day}`;
      }
    }

    function onStartDateChanged() {
      const inp = document.getElementById('startDateInput');
      if (!inp) return;
      const val = inp.value.trim().replace(/-/g, '/');
      inp.value = val;
      saveStartDate(currentTrack, currentWeekNum, val);
    }

    async function onWeekChanged() {
      const sel = document.getElementById('weekSelector');
      if (!sel) return;
      currentWeekNum = parseInt(sel.value, 10) || 1;
      syncStartDateInput();
      await refreshWeekProgress();
    }

    async function refreshWeekProgress() {
      if (!window.pywebview) return;
      const prog = await window.pywebview.api.get_week_progress(currentTrack, currentWeekNum);
      renderWeekChecklist(prog);
    }
    window.refreshWeekProgress = refreshWeekProgress;

    function renderWeekChecklist(prog) {
      const box = document.getElementById('weekChecklistItems');
      if (!box || !prog || !prog.items) return;
      const items = prog.items;
      const wStr = String(currentWeekNum).padStart(2, '0');

      if (currentTrack === 'junior') {
        let html = '';
        for (let d = 1; d <= 5; d++) {
          const sSt = items[`d${d}_slide`] || 'pending';
          const qSt = items[`d${d}_offline`] || 'pending';
          html += `<button class="btn btn-outline" onclick="onLoadSheetDay(${d})" style="padding: 3px 8px; font-size: 0.74rem; gap: 4px;" title="點擊載入 W${wStr}-D${d}（點擊 🟡 燈號可直接標記已確認）">
            <strong>D${d}</strong>
            <span onclick="onToggleStatusIcon(event, 'd${d}_slide', '${sSt}')" title="投影片狀態（點擊切換確認）" style="cursor: pointer;">${statusIcon(sSt)}</span>
            <span onclick="onToggleStatusIcon(event, 'd${d}_offline', '${qSt}')" title="平日考題狀態（點擊切換確認）" style="cursor: pointer;">${statusIcon(qSt)}</span>
          </button>`;
        }
        const liveSt = items['live_quiz'] || 'pending';
        html += `<button class="btn btn-outline" onclick="onGenerateQuizMode('live')" style="padding: 4px 10px; font-size: 0.75rem; color: #fbbf24; border-color: rgba(251, 191, 36, 0.45); margin-left: auto;" title="自動彙整 W${wStr} 週一～週五共 50 字生成週日連線考題（點擊 🟡 燈號可直接標記已確認）">
          🏆 週日連線考題 (JW${wStr}T) <span onclick="onToggleStatusIcon(event, 'live_quiz', '${liveSt}')" title="點擊切換確認狀態" style="cursor: pointer;">${statusIcon(liveSt)}</span>
        </button>`;
        box.innerHTML = html;
      } else {
        const sSt = items['slide'] || 'pending';
        const oSt = items['offline_quiz'] || 'pending';
        const lSt = items['live_quiz'] || 'pending';
        box.innerHTML = `
          <button class="btn btn-outline" onclick="onLoadSheetDay(1)" style="padding: 4px 10px; font-size: 0.75rem; color: #38bdf8; border-color: rgba(56, 189, 248, 0.4);">
            📥 載入 EW${wStr} (20字) <span onclick="onToggleStatusIcon(event, 'slide', '${sSt}')" title="點擊切換確認狀態" style="cursor: pointer;">${statusIcon(sSt)}</span>
          </button>
          <button class="btn btn-outline" onclick="onGenerateQuizMode('daily')" style="padding: 4px 10px; font-size: 0.75rem; color: #34d399; border-color: rgba(52, 211, 153, 0.4);" title="本機即時生成 60 題 Blooket 離線考題">
            ⚡ 平日離線考題 (EW${wStr}) <span onclick="onToggleStatusIcon(event, 'offline_quiz', '${oSt}')" title="點擊切換確認狀態" style="cursor: pointer;">${statusIcon(oSt)}</span>
          </button>
          <button class="btn btn-outline" onclick="onGenerateQuizMode('live')" style="padding: 4px 10px; font-size: 0.75rem; color: #fbbf24; border-color: rgba(251, 191, 36, 0.45); margin-left: auto;" title="透過 Gemini 生成 20 題週一總複習連線考題">
            🏆 週一連線考題 (EW${wStr}T) <span onclick="onToggleStatusIcon(event, 'live_quiz', '${lSt}')" title="點擊切換確認狀態" style="cursor: pointer;">${statusIcon(lSt)}</span>
          </button>
        `;
      }
    }

    async function onToggleStatusIcon(ev, itemKey, currentSt) {
      ev.stopPropagation();
      if (!window.pywebview || currentSt === 'pending') return;
      const nextSt = currentSt === 'confirmed' ? 'generated' : 'confirmed';
      await window.pywebview.api.confirm_progress_item(currentTrack, currentWeekNum, itemKey, nextSt);
      await refreshWeekProgress();
    }

    async function onLoadSheetDay(dayNum) {
      if (!window.pywebview) return;
      currentDayNum = dayNum || 1;
      const inp = document.getElementById('startDateInput');
      const startDateStr = inp ? inp.value.trim().replace(/-/g, '/') : '';
      if (startDateStr) saveStartDate(currentTrack, currentWeekNum, startDateStr);
      const res = await window.pywebview.api.load_from_sheet(currentTrack, currentWeekNum, currentDayNum, 'daily', startDateStr);
      if (res && res.ok) {
        document.getElementById('wordsInput').value = res.text;
        wordsMemory[currentTrack] = res.text;
        if (res.filename) {
          document.getElementById('filenameInput').value = res.filename;
        } else {
          tryAutoFilename(res.text);
        }
      } else {
        alert('讀取 Google Sheet 失敗：' + (res && res.error ? res.error : '未知錯誤'));
      }
    }

    function onGenerateQuizMode(mode) {
      if (!window.pywebview) return;
      const words = document.getElementById('wordsInput').value;
      setQuizCompleteState(false);
      window.pywebview.api.generate_quiz_by_mode(currentTrack, mode, currentWeekNum, currentDayNum, words);
    }

    async function onConfirmQuizOk() {
      if (!window.pywebview || !latestQuizMeta) return;
      await window.pywebview.api.confirm_progress_item(
        latestQuizMeta.track,
        latestQuizMeta.week,
        latestQuizMeta.item_key,
        'confirmed'
      );
      setQuizCompleteState(false);
      await refreshWeekProgress();
    }

    function onStartGenerateQuiz() {
      const words = document.getElementById('wordsInput').value;
      if (!words.trim()) {
        alert("請先輸入國中組單字資料！");
        return;
      }
      setQuizCompleteState(false);
      window.pywebview.api.generate_blooket_quiz(words);
    }

    let pendingQuizFilename = "";
    function showQuizPromptModal(quizFilename) {
      pendingQuizFilename = quizFilename || "";
      const fnEl = document.getElementById('quizModalFilename');
      if (fnEl) fnEl.textContent = pendingQuizFilename;
      document.getElementById('quizPromptModal').style.display = 'flex';
    }

    function closeQuizPromptModal() {
      document.getElementById('quizPromptModal').style.display = 'none';
    }

    function confirmGenerateQuizFromModal() {
      closeQuizPromptModal();
      const words = document.getElementById('wordsInput').value;
      setQuizCompleteState(false);
      window.pywebview.api.generate_blooket_quiz(words);
    }

    function setQuizCompleteState(isComplete, payload) {
      const banner = document.getElementById('quizCompleteBanner');
      const filenameText = document.getElementById('quizFilenameText');
      const summaryText = document.getElementById('quizSummaryText');
      const confirmBtn = document.getElementById('btnConfirmQuizOk');
      if (isComplete) {
        banner.style.display = 'flex';
        if (typeof payload === 'object' && payload !== null) {
          latestQuizMeta = payload;
          if (filenameText) filenameText.textContent = payload.filename || '';
          if (summaryText) summaryText.textContent = `${payload.summary || ''}（已存入 ${payload.folder || ''}，請開啟確認無誤後按確認）`;
          if (confirmBtn) confirmBtn.style.display = 'inline-flex';
        } else {
          latestQuizMeta = null;
          if (filenameText) filenameText.textContent = payload || '';
          if (summaryText) summaryText.textContent = 'Blooket Import Template CSV 已存檔，可直接開啟確認。';
          if (confirmBtn) confirmBtn.style.display = 'none';
        }
      } else {
        banner.style.display = 'none';
      }
    }

    function onOpenLatestQuiz() {
      if (window.pywebview) {
        window.pywebview.api.open_latest_quiz();
      }
    }

    function onOpenQuizzesFolder() {
      if (window.pywebview) {
        window.pywebview.api.open_quizzes_folder(currentTrack);
      }
    }

    function getSchoolYear(yearNum, monthNum, startMonth = 9) {
      return monthNum >= startMonth ? yearNum : yearNum - 1;
    }

    function tryAutoFilename(text) {
      if (!text) return;
      const fnInput = document.getElementById('filenameInput');
      
      if (currentTrack === 'junior') {
        // 國中組：[W03]2026/09/18(五) -> 2026_w03d5（學年以 9 月為起始）
        const match = text.match(/(?:日期[：:])?\s*[\[［]?[WwＷｗ]0*(\d+)[\]］]?\s*(\d{4})[\/\-](\d{1,2})[\/\-](\d{1,2})(?:\(([\u4e00\u4e8c\u4e09\u56db\u4e94\u516d\u65e5])\))?/);
        if (match) {
          const weekNum = match[1].padStart(2, '0');
          const week = `w${weekNum}`;
          const monthNum = parseInt(match[3], 10);
          const year = String(getSchoolYear(parseInt(match[2], 10), monthNum, 9));
          const weekdayMap = {'一':'d1', '二':'d2', '三':'d3', '四':'d4', '五':'d5', '六':'d6', '日':'d7'};
          const daySuffix = match[5] && weekdayMap[match[5]] ? weekdayMap[match[5]] : '';
          if (daySuffix) {
            fnInput.value = `${year}_${week}${daySuffix}`;
          } else {
            const month = match[3].padStart(2, '0');
            const day = match[4].padStart(2, '0');
            fnInput.value = `${year}_${week}_${month}${day}`;
          }
        }
      } else {
        // 國小組：[W02]2026/09/07~09/14 -> 2026_ew02（學年以 9 月為起始）
        const match = text.match(/(?:日期[：:])?\s*[\[［]?[WwＷｗ]0*(\d+)[\]］]?\s*(\d{4})(?:[\/\-](\d{1,2}))?/);
        if (match) {
          const weekNum = match[1].padStart(2, '0');
          const rawYear = parseInt(match[2], 10);
          const monthNum = match[3] ? parseInt(match[3], 10) : 9;
          const year = String(getSchoolYear(rawYear, monthNum, 9));
          fnInput.value = `${year}_ew${weekNum}`;
        }
      }
    }

    function onLoadSample() {
      const sample = sampleWords[currentTrack] || "";
      if (sample) {
        document.getElementById('wordsInput').value = sample;
        wordsMemory[currentTrack] = sample;
        tryAutoFilename(sample);
      }
    }

    function onClearWords() {
      document.getElementById('wordsInput').value = '';
      wordsMemory[currentTrack] = '';
      document.getElementById('filenameInput').value = '';
    }

    function onStartGenerate() {
      const words = document.getElementById('wordsInput').value;
      const filename = document.getElementById('filenameInput').value;
      if (!words.trim()) {
        alert("請先輸入單字資料！");
        return;
      }
      setPendingConfirmState(false);
      window.pywebview.api.start_generation(currentTrack, words, filename);
    }

    function onStopGenerate() {
      if (confirm("確定要強制中斷當前生成流程嗎？")) {
        window.pywebview.api.stop_generation();
      }
    }

    function onPreviewLatest() {
      window.pywebview.api.preview_latest();
    }

    function onOpenFolder() {
      window.pywebview.api.open_slides_folder();
    }

    function onLoginBadgeClick() {
      window.pywebview.api.manual_login_google();
    }

    function setPendingConfirmState(isPending, filename) {
      const banner = document.getElementById('pendingConfirmBanner');
      const filenameText = document.getElementById('pendingFilenameText');
      if (isPending) {
        banner.style.display = 'flex';
        if (filenameText) filenameText.textContent = filename || '';
      } else {
        banner.style.display = 'none';
      }
    }

    function onConfirmUpload() {
      if (window.pywebview) {
        window.pywebview.api.confirm_upload_github();
      }
    }

    function onCancelPendingUpload() {
      if (confirm(`確定要強制結束作業且不上傳 GitHub 嗎？\n（本地已產生的投影片檔案將予以保留）`)) {
        if (window.pywebview) {
          window.pywebview.api.cancel_pending_upload();
        }
      }
    }

    function onRegenerate() {
      if (confirm("確定要放棄當前產出的投影片並重新生成嗎？")) {
        if (window.pywebview) {
          const words = document.getElementById('wordsInput') ? document.getElementById('wordsInput').value : '';
          const filename = document.getElementById('filenameInput') ? document.getElementById('filenameInput').value : '';
          setPendingConfirmState(false);
          window.pywebview.api.regenerate_current(currentTrack, words, filename);
        }
      }
    }

    function setRunningState(isRunning, msg) {
      const btn = document.getElementById('generateBtn');
      const stopBtn = document.getElementById('stopBtn');
      btn.disabled = isRunning;
      if (isRunning) {
        btn.textContent = '⏳ 正在處理中，請稍候...';
        stopBtn.style.display = 'inline-flex';
        document.getElementById('statusIndicator').textContent = msg || '執行中';
      } else {
        btn.textContent = '🚀 開始自動生成單字投影片';
        stopBtn.style.display = 'none';
        document.getElementById('statusIndicator').textContent = '閒置就緒';
      }
    }

    function setLoginState(state) {
      const badge = document.getElementById('loginBadge');
      if (state === 'logged_in') {
        badge.textContent = '● Google 已連線';
        badge.className = 'badge connected';
      } else if (state === 'logging_in') {
        badge.textContent = '● 請在 Chrome 登入...';
        badge.className = 'badge checking';
      } else if (state === 'checking') {
        badge.textContent = '● 檢查登入中...';
        badge.className = 'badge checking';
      } else {
        badge.textContent = '● 點擊登入 Google';
        badge.className = 'badge disconnected';
      }
    }

    function updateStatus(text, progress) {
      document.getElementById('statusText').textContent = text;
      if (progress >= 0) {
        document.getElementById('progressBar').style.width = (progress * 100) + '%';
      }
    }

    function appendLog(line) {
      const container = document.getElementById('logContainer');
      const div = document.createElement('div');
      div.className = 'log-line';
      div.textContent = line;
      container.appendChild(div);
      container.scrollTop = container.scrollHeight;
    }

    function openSettingsModal() {
      document.getElementById('settingsModal').style.display = 'flex';
    }

    function closeSettingsModal() {
      document.getElementById('settingsModal').style.display = 'none';
    }

    async function saveSettings() {
      const repoUrl = document.getElementById('settingRepoUrl').value;
      const juniorUrl = document.getElementById('settingJuniorUrl').value;
      const elemUrl = document.getElementById('settingElemUrl').value;

      if (repoUrl && window.pywebview) {
        await window.pywebview.api.set_repo(repoUrl);
      }
      if (juniorUrl && tracksData.junior && window.pywebview) {
        await window.pywebview.api.save_track_settings('junior', juniorUrl, tracksData.junior.prompt_template || '');
      }
      if (elemUrl && tracksData.elem && window.pywebview) {
        await window.pywebview.api.save_track_settings('elem', elemUrl, tracksData.elem.prompt_template || '');
      }

      closeSettingsModal();
      alert("設定已儲存！");
    }
  </script>
</body>
</html>
"""

def get_school_year(year: int, month: int, start_month: int = 9) -> int:
    """依學年起始月份（預設 9 月）換算檔名使用的學年起始年"""
    return year if month >= start_month else year - 1

def get_auto_filename_py(text, track_id="junior"):
    if not text:
        return ""
    if track_id == "junior":
        m = re.search(r'(?:日期[：:])?\s*[\[［]?[WwＷｗ]0*(\d+)[\]］]?\s*(\d{4})[\/\-](\d{1,2})[\/\-](\d{1,2})(?:\(([\u4e00\u4e8c\u4e09\u56db\u4e94\u516d\u65e5])\))?', text)
        if m:
            week = f"w{m.group(1).zfill(2)}"
            year = str(get_school_year(int(m.group(2)), int(m.group(3)), start_month=9))
            w_map = {'一':'d1', '二':'d2', '三':'d3', '四':'d4', '五':'d5', '六':'d6', '日':'d7'}
            d_suffix = w_map.get(m.group(5), '') if m.group(5) else ''
            if d_suffix:
                return f"{year}_{week}{d_suffix}"
            else:
                return f"{year}_{week}_{m.group(3).zfill(2)}{m.group(4).zfill(2)}"
    else:
        m = re.search(r'(?:日期[：:])?\s*[\[［]?[WwＷｗ]0*(\d+)[\]］]?\s*(\d{4})(?:[\/\-](\d{1,2}))?', text)
        if m:
            w_num = m.group(1).zfill(2)
            raw_year = int(m.group(2))
            month_num = int(m.group(3)) if m.group(3) else 9
            year = str(get_school_year(raw_year, month_num, start_month=9))
            return f"{year}_ew{w_num}"
    return ""

def main():
    api = AppAPI()
    ver = get_app_version()
    
    sample_words = ""
    words_file = BASE_DIR / "words_junior.txt"
    if words_file.exists():
        try:
            sample_words = words_file.read_text(encoding="utf-8").strip()
        except Exception:
            pass

    html_content = HTML_TEMPLATE.replace('id="appVersion">v1.0.0<', f'id="appVersion">v{ver}<')
    if sample_words:
        safe_sample = sample_words.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        html_content = html_content.replace(
            '<textarea id="wordsInput" placeholder="在此貼入單字清單資料..."></textarea>',
            f'<textarea id="wordsInput" placeholder="在此貼入單字清單資料...">{safe_sample}</textarea>'
        )
        auto_fn = get_auto_filename_py(sample_words, "junior")
        if auto_fn:
            html_content = html_content.replace(
                '<input type="text" id="filenameInput" placeholder=',
                f'<input type="text" id="filenameInput" value="{auto_fn}" placeholder='
            )

    window = webview.create_window(
        title=f"單字投影片自動生成器 v{ver}",
        html=html_content,
        js_api=api,
        width=1000,
        height=720,
        min_size=(900, 640),
        text_select=True
    )
    api.set_window(window)
    webview.start(debug=False)

if __name__ == "__main__":
    main()
