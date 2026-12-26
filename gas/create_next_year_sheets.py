#!/usr/bin/env python3
"""
自動建立下年度的國小 ({year}) 與國中 ({year}-國中) 工作表。
若工作表已存在則略過，不會覆蓋既有內容。

用法：
  .venv/bin/python gas/create_next_year_sheets.py          # 建立明年度工作表
  .venv/bin/python gas/create_next_year_sheets.py 2028     # 建立指定年度工作表
"""

import datetime
import os
import subprocess
import sys
import gspread
import requests

SPREADSHEET_ID = "1INLyaej_5a_kyeKwe0zrvtsa5K5XkAsg9ry4Vs7HMG8"
GAS_WEBAPP_URL = "https://script.google.com/macros/s/AKfycbw2yI8Rb6X3i1MeOFxjp73-K50Uv7pvXDAXtysWipIVbjWKZSQZqHDrfxJyyxD6_Kre/exec"
WEEKDAYS = ["一", "二", "三", "四", "五", "六", "日"]  # Mon=0 .. Sun=6


def send_macos_notification(title: str, message: str):
    try:
        subprocess.run(
            ["osascript", "-e", f'display notification "{message}" with title "{title}"'],
            check=False,
        )
    except Exception as e:
        print(f"[警告] macOS 通知失敗：{e}")


def send_email_via_gas(subject: str, body: str):
    try:
        resp = requests.get(
            GAS_WEBAPP_URL,
            params={"func": "sendNotifyEmail", "subject": subject, "body": body},
            timeout=20,
        )
        print(f"[寄信] HTTP {resp.status_code}")
    except Exception as e:
        print(f"[警告] 透過 Apps Script 寄信失敗：{e}")


def create_year_sheet(sh, target_name: str, template_name: str, year: int) -> bool:
    existing = [ws.title for ws in sh.worksheets()]
    if target_name in existing:
        print(f"[略過] 工作表「{target_name}」已存在。")
        return False

    if template_name in existing:
        template_ws = sh.worksheet(template_name)
        ws = template_ws.duplicate(new_sheet_name=target_name)
        if ws.row_count > 1:
            ws.batch_clear([f"A2:F{ws.row_count}"])
        print(f"[建立] 已從「{template_name}」複製並建立「{target_name}」。")
    else:
        ws = sh.add_worksheet(title=target_name, rows=400, cols=6)
        ws.update(
            range_name="A1:D1",
            values=[["日期", "", "早上通知訊息內容", "晚上拼字練習內容"]],
        )
        print(f"[建立] 找不到範本「{template_name}」，已建立空白工作表「{target_name}」。")

    rows = []
    d = datetime.date(year, 1, 1)
    while d.year == year:
        rows.append([f"{d.year}/{d.month}/{d.day}", WEEKDAYS[d.weekday()]])
        d += datetime.timedelta(days=1)

    ws.update(
        range_name=f"A2:B{len(rows) + 1}",
        values=rows,
        value_input_option="USER_ENTERED",
    )
    print(f"[完成] 「{target_name}」已寫入 {year} 年全部 {len(rows)} 天（{rows[0][0]} {rows[0][1]} ～ {rows[-1][0]} {rows[-1][1]}）。")
    return True


def main():
    year = int(sys.argv[1]) if len(sys.argv) > 1 else datetime.date.today().year + 1
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    marker_path = os.path.join(repo_root, "gas", ".last_created_year")

    # 若今年已經成功建立過明年度工作表，直接退出不連 API 也不重複通知
    if os.path.exists(marker_path):
        with open(marker_path, "r", encoding="utf-8") as f:
            if f.read().strip() == str(year):
                print(f"[略過] {year} 年度工作表已完成過，今年不再執行。")
                return

    cred_path = os.path.join(repo_root, "service_account.json")

    gc = gspread.service_account(filename=cred_path)
    sh = gc.open_by_key(SPREADSHEET_ID)

    created = []
    for target, template in [
        (str(year), str(year - 1)),
        (f"{year}-國中", f"{year - 1}-國中"),
    ]:
        if create_year_sheet(sh, target, template, year):
            created.append(target)

    with open(marker_path, "w", encoding="utf-8") as f:
        f.write(str(year))

    if created:
        names = "、".join(created)
        title = f"已自動建立 {year} 年度工作表"
        body = f"已在「慧柔英文課程系統」自動建立：{names}，並填寫好 {year} 年全部日期與星期幾。"
        send_macos_notification(title, body)
        send_email_via_gas(title, body)


if __name__ == "__main__":
    main()
