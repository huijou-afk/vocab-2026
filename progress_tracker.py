import json
import os
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(os.environ.get("VOCAB_PROJECT_DIR", Path(__file__).parent.resolve()))
PROGRESS_FILE = BASE_DIR / "progress.json"
ACADEMIC_YEAR = 2026


def _load_raw():
    if PROGRESS_FILE.exists():
        try:
            return json.loads(PROGRESS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"junior": {}, "elem": {}}


def _save_raw(data):
    PROGRESS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _week_key(week_num: int) -> str:
    return f"W{int(week_num):02d}"


def _junior_quiz_exists(week_num: int, day_num: int) -> bool:
    w = f"W{week_num:02d}"
    qdir = BASE_DIR / "junior" / "quizzes"
    return (qdir / f"{w}-{day_num}.csv").exists() or (qdir / w / f"{w}-{day_num}.csv").exists()


def _junior_live_exists(week_num: int) -> bool:
    qdir = BASE_DIR / "junior" / "quizzes"
    fn = f"JW{week_num:02d}T.csv"
    return (qdir / fn).exists() or (qdir / f"W{week_num:02d}" / fn).exists()


def _elem_offline_exists(week_num: int) -> bool:
    qdir = BASE_DIR / "elem" / "quizzes"
    fn = f"EW{week_num:02d}.csv"
    return (qdir / fn).exists() or (qdir / f"EW{week_num:02d}" / fn).exists()


def _elem_live_exists(week_num: int) -> bool:
    qdir = BASE_DIR / "elem" / "quizzes"
    fn = f"EW{week_num:02d}T.csv"
    return (qdir / fn).exists() or (qdir / f"EW{week_num:02d}" / fn).exists()


def get_week_progress(track_id: str, week_num: int) -> dict:
    """
    回傳該週各項目的狀態 ('pending' | 'generated' | 'confirmed')，
    同時自動掃描本機檔案，若檔案已存在且尚未記錄則自動標為 'generated'（不覆蓋已 'confirmed' 的狀態）。
    """
    data = _load_raw()
    wk = _week_key(week_num)
    track_map = data.setdefault(track_id, {})
    saved = track_map.get(wk, {})

    def resolve(item_key: str, exists_on_disk: bool) -> str:
        st = saved.get(item_key, "pending")
        if st == "confirmed":
            return "confirmed"
        if exists_on_disk:
            return "generated"
        return st

    result = {}
    if track_id == "junior":
        for d in range(1, 6):
            slide_exists = (BASE_DIR / "junior" / f"{ACADEMIC_YEAR}_w{week_num:02d}d{d}.html").exists()
            result[f"d{d}_slide"] = resolve(f"d{d}_slide", slide_exists)
            result[f"d{d}_offline"] = resolve(f"d{d}_offline", _junior_quiz_exists(week_num, d))
        result["live_quiz"] = resolve("live_quiz", _junior_live_exists(week_num))
    else:
        slide_exists = (BASE_DIR / "elem" / f"{ACADEMIC_YEAR}_ew{week_num:02d}.html").exists()
        result["slide"] = resolve("slide", slide_exists)
        result["offline_quiz"] = resolve("offline_quiz", _elem_offline_exists(week_num))
        result["live_quiz"] = resolve("live_quiz", _elem_live_exists(week_num))

    return {
        "track": track_id,
        "week": int(week_num),
        "week_key": wk,
        "items": result,
    }


def set_item_status(track_id: str, week_num: int, item_key: str, status: str):
    """更新指定週次與項目的狀態 ('pending' | 'generated' | 'confirmed')"""
    data = _load_raw()
    wk = _week_key(week_num)
    track_map = data.setdefault(track_id, {})
    wk_map = track_map.setdefault(wk, {})
    wk_map[item_key] = status
    wk_map["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _save_raw(data)
    return get_week_progress(track_id, week_num)


def get_summary_status(track_id: str, max_week: int = 20) -> dict:
    """回傳目前最新有作業進度的週次與摘要"""
    latest_active = 1
    for w in range(1, max_week + 1):
        prog = get_week_progress(track_id, w)["items"]
        if any(v != "pending" for v in prog.values()):
            latest_active = w
    return {
        "latest_week": latest_active,
        "progress": get_week_progress(track_id, latest_active),
    }
