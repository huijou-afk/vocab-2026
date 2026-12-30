import os
from datetime import datetime, timedelta
from pathlib import Path

try:
    import gspread
    from google.oauth2.service_account import Credentials
except ImportError:
    gspread = None
    Credentials = None

BASE_DIR = Path(os.environ.get("VOCAB_PROJECT_DIR", Path(__file__).parent.resolve()))
DEFAULT_SPREADSHEET_ID = "1mI-tGp0PsJMj73nAvycttg8t_nwmg4TK9727ih1AGB4"
JUNIOR_SHEET_NAME = "國中2000單"
ELEM_SHEET_NAME = "國小600單"

# 2026 學年度 W01 基準日：2026/09/07 (一)
ACADEMIC_YEAR = 2026
W01_MONDAY = datetime(2026, 9, 7)
WEEKDAY_CN = ["一", "二", "三", "四", "五", "六", "日"]

_CACHE = {
    "junior": None,
    "elem": None,
}


def _find_service_account():
    candidates = [
        BASE_DIR / "service_account.json",
        Path(__file__).parent.resolve() / "service_account.json",
        Path.cwd() / "service_account.json",
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def _get_spreadsheet(spreadsheet_id=DEFAULT_SPREADSHEET_ID):
    if gspread is None or Credentials is None:
        raise RuntimeError("尚未安裝 gspread / google-auth 套件，無法讀取 Google Sheet。")
    sa_path = _find_service_account()
    if not sa_path:
        raise FileNotFoundError("找不到 service_account.json，無法連線至 Google Sheet。")
    scopes = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
    creds = Credentials.from_service_account_file(str(sa_path), scopes=scopes)
    gc = gspread.authorize(creds)
    return gc.open_by_key(spreadsheet_id)


def _load_raw_rows(track_id: str, force_refresh: bool = False):
    if not force_refresh and _CACHE.get(track_id) is not None:
        return _CACHE[track_id]

    sh = _get_spreadsheet()
    sheet_name = JUNIOR_SHEET_NAME if track_id == "junior" else ELEM_SHEET_NAME
    ws = sh.worksheet(sheet_name)
    rows = ws.get_all_values()
    if not rows:
        _CACHE[track_id] = []
        return []

    parsed = []
    if track_id == "junior":
        # ['分級', '編號', '分類', '週次', '天', '編號', '單字', '中文', '搭配詞', '例句', ...]
        for r in rows[1:]:
            if len(r) < 8:
                continue
            w_str = r[3].strip()
            d_str = r[4].strip()
            word = r[6].strip()
            if not word or not w_str.isdigit() or not d_str.isdigit():
                continue
            parsed.append({
                "category": r[2].strip(),
                "week": int(w_str),
                "day": int(d_str),
                "word": word,
                "zh": r[7].strip(),
                "collocation": r[8].strip() if len(r) > 8 else "",
                "sentence": r[9].strip() if len(r) > 9 else "",
            })
    else:
        # ['分級', '編號', '週次', '分類', '單字', '中文', '搭配詞', '例句', ...]
        for r in rows[1:]:
            if len(r) < 6:
                continue
            w_str = r[2].strip()
            word = r[4].strip()
            if not word or not w_str.isdigit():
                continue
            parsed.append({
                "week": int(w_str),
                "category": r[3].strip(),
                "word": word,
                "zh": r[5].strip(),
                "collocation": r[6].strip() if len(r) > 6 else "",
                "sentence": r[7].strip() if len(r) > 7 else "",
            })

    _CACHE[track_id] = parsed
    return parsed


def clear_cache():
    _CACHE["junior"] = None
    _CACHE["elem"] = None


def list_weeks(track_id: str, force_refresh: bool = False):
    rows = _load_raw_rows(track_id, force_refresh=force_refresh)
    return sorted({r["week"] for r in rows})


def _parse_start_date(start_date_str):
    """解析使用者輸入的起始日期 (支援 YYYY/MM/DD 或 YYYY-MM-DD)"""
    if not start_date_str:
        return None
    s = str(start_date_str).strip().replace("-", "/")
    for fmt in ("%Y/%m/%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


def compute_junior_date_header(week_num: int, day_num: int, start_date_str: str = None) -> str:
    base_dt = _parse_start_date(start_date_str) or (W01_MONDAY + timedelta(days=(week_num - 1) * 7))
    dt = base_dt + timedelta(days=(day_num - 1))
    wd = WEEKDAY_CN[dt.weekday()]
    return f"日期：[W{week_num:02d}]{dt.strftime('%Y/%m/%d')}({wd})"


def compute_elem_date_header(week_num: int, start_date_str: str = None) -> str:
    start_dt = _parse_start_date(start_date_str) or (W01_MONDAY + timedelta(days=(week_num - 1) * 7))
    end_dt = start_dt + timedelta(days=6)
    return f"日期：[W{week_num:02d}]{start_dt.strftime('%Y/%m/%d')}~{end_dt.strftime('%m/%d')}"


def get_default_start_date_str(week_num: int) -> str:
    dt = W01_MONDAY + timedelta(days=(int(week_num) - 1) * 7)
    return dt.strftime("%Y/%m/%d")


def load_junior_day(week_num: int, day_num: int, force_refresh: bool = False, start_date_str: str = None):
    rows = _load_raw_rows("junior", force_refresh=force_refresh)
    items = [r for r in rows if r["week"] == int(week_num) and r["day"] == int(day_num)]
    header = compute_junior_date_header(int(week_num), int(day_num), start_date_str=start_date_str)
    lines = [header]
    for it in items:
        lines.append(f"{it['word']}\t{it['zh']}\t{it['collocation']}\t{it['sentence']}")
    filename = f"{ACADEMIC_YEAR}_w{int(week_num):02d}d{int(day_num)}"
    return {
        "text": "\n".join(lines),
        "filename": filename,
        "count": len(items),
        "items": items,
    }


def load_junior_week(week_num: int, force_refresh: bool = False):
    rows = _load_raw_rows("junior", force_refresh=force_refresh)
    items = [r for r in rows if r["week"] == int(week_num)]
    items.sort(key=lambda x: x["day"])
    header = f"日期：[W{int(week_num):02d}] 整週總複習"
    lines = [header]
    for it in items:
        lines.append(f"{it['word']}\t{it['zh']}\t{it['collocation']}\t{it['sentence']}")
    return {
        "text": "\n".join(lines),
        "filename": f"JW{int(week_num):02d}T.csv",
        "count": len(items),
        "items": items,
    }


def load_elem_week(week_num: int, force_refresh: bool = False, start_date_str: str = None):
    rows = _load_raw_rows("elem", force_refresh=force_refresh)
    items = [r for r in rows if r["week"] == int(week_num)]
    header = compute_elem_date_header(int(week_num), start_date_str=start_date_str)
    lines = [header]
    for it in items:
        lines.append(f"{it['category']}\t{it['word']}\t{it['zh']}\t{it['collocation']}\t{it['sentence']}")
    filename = f"{ACADEMIC_YEAR}_ew{int(week_num):02d}"
    return {
        "text": "\n".join(lines),
        "filename": filename,
        "count": len(items),
        "items": items,
    }
