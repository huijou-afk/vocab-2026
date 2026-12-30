import re
from datetime import datetime
from pathlib import Path
import slide_builder
from slide_builder import parse_input_words

def get_quiz_filename(text, custom_fn=None):
    """
    根據使用者輸入的國中單字資料標題或投影片檔名，推算 Blooket 考題檔名 (如 W08-5.csv)
    週一: WXX-1.csv, 週二: WXX-2.csv, ..., 週五: WXX-5.csv
    """
    # 0. 先看 custom_fn (例如 2026_w08d5, W08-5 等)
    if custom_fn:
        m_fn = re.search(r'[Ww](\d+)[-_]?[dD]?(\d)', str(custom_fn))
        if m_fn:
            return f"W{int(m_fn.group(1)):02d}-{int(m_fn.group(2))}.csv"

    week_str = "W01"
    day_num = 1

    if not text:
        return f"{week_str}-{day_num}.csv"

    # 1. 解析週次 [W08] -> W08
    m_w = re.search(r'[\[［]?[WwＷｗ]0*(\d+)[\]］]?', text)
    if m_w:
        week_str = f"W{int(m_w.group(1)):02d}"

    # 2. 解析星期幾 (一) ~ (日)
    w_map = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '日': 7, '天': 7}
    m_day = re.search(r'\(([\u4e00\u4e8c\u4e09\u56db\u4e94\u516d\u65e5天])\)', text)
    if m_day and m_day.group(1) in w_map:
        day_num = w_map[m_day.group(1)]
    else:
        # 若未直接標註星期，嘗試依日期 YYYY/MM/DD 計算星期
        m_date = re.search(r'(\d{4})[\/\-](\d{1,2})[\/\-](\d{1,2})', text)
        if m_date:
            try:
                y, m, d = int(m_date.group(1)), int(m_date.group(2)), int(m_date.group(3))
                day_num = datetime(y, m, d).isoweekday()
            except Exception:
                day_num = 1

    return f"{week_str}-{day_num}.csv"

def build_blooket_quiz_prompt(raw_text, filename=None):
    """
    根據國中單字資料組裝發送至 Gemini 新對話的 50 題 Blooket 考題 Prompt
    """
    if not filename:
        filename = get_quiz_filename(raw_text)
    week_title, parsed_words = parse_input_words(raw_text)

    # 格式化 10 個單字列表：單字 中文 搭配詞 例句
    formatted_word_lines = []
    for item in parsed_words:
        w = item.get("word", "").strip()
        cn = item.get("posChinese", "").strip()
        
        # 搭配詞字串
        col = item.get("collocation", {})
        col_parts = []
        if col.get("en") and col.get("cn"):
            col_parts.append(f"{col['en']} ({col['cn']})")
        if col.get("extraEn") and col.get("extraCn"):
            col_parts.append(f"{col['extraEn']} ({col['extraCn']})")
        col_str = " / ".join(col_parts) if col_parts else ""

        # 例句字串
        sen = item.get("sentence", {})
        sen_str = ""
        if sen.get("en"):
            if sen.get("cn"):
                sen_str = f"{sen['en']} ({sen['cn']})"
            else:
                sen_str = sen['en']

        line_str = f"{w}\t{cn}\t{col_str}\t{sen_str}".strip()
        formatted_word_lines.append(line_str)

    words_block = "\n".join(formatted_word_lines)

    prompt = f"""你是一位專業的國中英語教材設計師。我會提供 10 個英文單字、中文意思、搭配詞、例句。請根據這些單字，嚴格遵守以下規則產出csv表格（檔名：{filename})。

{words_block}

**規則：**
1. 請建立一個 50 題的表格，第一列第一欄為："Blooket Import Template"（注意："Blooket Import Template" 必須在同一列，切勿換行），其他欄位空白，即第一列完整內容固定為：`"Blooket Import Template",,,,,,,`。第二列欄位標題為：`Question #,Question Text,Answer 1,Answer 2,Answer 3,Answer 4,Time Limit (sec),Correct Answer(s)`
2. **所有題目的設定：** `Time Limit (sec)` 設為 **20**，`Correct Answer(s)` 設為 **1**（代表 Answer 1 永遠是正確答案），`Answer 4` 設為空白。
3. **題號 1-10 (英翻中)：**
   - Question Text: [英文單字]
   - Answer 1: [正確中文]
   - Answer 2 & 3: [從這10個單字中隨機挑選的其他錯誤中文]
4. **題號 11-20 (中翻英)：**
   - Question Text: [中文意思]
   - Answer 1: [正確英文單字]
   - Answer 2 & 3: [從這10個單字中隨機挑選的其他錯誤英文單字]
5. **題號 21-30 (聽力題)：**
   - Question Text: 固定為 "Find the correct answer 下面哪一個正確？"
   - Answer 1: [依序放入這10個英文單字]
   - Answer 2 & 3: [從這10個單字中隨機挑選的其他錯誤英文單字]
6. **題號 31-40 (例句填空)：**
   - 來源：例句內容產生考題。
   - Question Text: 將例句中的目標單字挖空變成 ______，並在題目下方附上完整中文翻譯（包含空格處）。
   範例：______like to read books in my free time. (______喜歡在空閒時間看書。)
   - Answer 1: [正確的目標英文單字]
   - Answer 2 & 3 (關鍵規則): **必須使用語意完全錯誤、邏輯不通的國中會考單字** (例如: Saturday, mother, enough ...)。
     - **絕對禁止**考文法 (如單複數變化或詞性)。
     - **優先使用**列表單字。
     - **允許使用**若列表單字皆可為答案，則允許使用列表以外的其他單字。
     - 選項中**不要**出現中文。
     - 範例: 若題目是 "The ____ is blue." (正解 ink)，錯誤選項請給 "banana", "pig" (明顯不是藍色的東西)。
7. **題號 41-50 (搭配詞考題)：**
   - 來源：根據提供的單字與搭配詞設計語意情境例句。
   - Question Text: 將例句中的目標搭配詞或單字挖空變成 ______，並在題目下方附上完整中文翻譯（包含空格處）。

   範例： The sky is getting dark, and ______ that it doesn't rain before we get home.（天色越來越暗了，______在我們到家前不要下雨。）
   - Answer 1: [正確的目標搭配詞]
   - Answer 2 & 3 (關鍵規則): **必須使用語意完全錯誤、邏輯不通的國中會考單字** (例如: Saturday, mother, enough ...)。
     - 必須使用語意完全錯誤、邏輯不通的國中會考單字或詞組。
     - 選項中絕對禁止出現中文，僅保留純英文選項。
     - 絕對禁止考純文法陷阱（如單複數、時態變化或同義近義詞辨析），重點在於語意邏輯是否合理。
     - 優先使用提供的列表單字/搭配詞作為干擾項；若列表單字放入後語意依然通順，則允許使用列表外的其他基礎國中英文單字（如：banana、Saturday、kitchen）。
     - 範例： 若目標為 natural beauty（自然美景），錯誤選項請給 beauty salon (美容院)、group work (分組合作) 或 kitchen table 等在該情境下明顯荒謬、不合邏輯的選項。

在產生題號 31-50 的干擾選項（Answer 2 與 Answer 3）時，必須從更廣泛的國中基礎單字庫中輪流抽樣，絕對禁止在多道題目中重複使用相同的錯誤選項，確保每題的干擾項具備高度獨立性與語意干擾效果。

【重要輸出規範】：
請將完整的 CSV 表格內容直接在對話框中用 ```csv 與 ``` 代碼區塊包覆輸出，請勿開啟或使用 Canvas 模式，亦請勿輸出任何多餘的解釋文字。請開始生成。"""

    return prompt, parsed_words

def clean_blooket_csv(raw_csv_text):
    """
    清洗 Gemini 輸出的 CSV 字串
    確保第一列為 "Blooket Import Template",,,,,,,
    第二列為 Question #,Question Text,Answer 1,Answer 2,Answer 3,Answer 4,Time Limit (sec),Correct Answer(s)
    並校驗每一題皆為標準 8 欄位 (Answer 4 空白, Time Limit 20, Correct Answer 1)
    """
    if not raw_csv_text:
        return ""

    text = raw_csv_text.strip()

    # 1. 提取 ```csv ... ``` 代碼區塊
    m = re.search(r'```(?:csv)?\s*([\s\S]*?)\s*```', text, re.IGNORECASE)
    if m:
        text = m.group(1).strip()
    elif text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    # 2. 移除任何已存在的 BOM，由存檔時統一指定 utf-8-sig 輸出
    text = text.lstrip("\ufeff").strip()

    # 3. 嚴格驗證必須為 Blooket 考題表格格式（絕不接受 JSON 或一般文章）
    low = text.lower()
    if "blooket" not in low and "question #" not in low and "question text" not in low:
        return ""

    # 4. 使用 csv.reader 解析，提取並校準每道題為標準 8 欄
    import csv, io
    reader = csv.reader(io.StringIO(text))
    question_rows = []
    for r in reader:
        if not r:
            continue
        first_col = r[0].strip()
        if first_col.isdigit():
            q_num = first_col
            q_text = r[1].strip() if len(r) > 1 else ""
            ans1 = r[2].strip() if len(r) > 2 else ""
            ans2 = r[3].strip() if len(r) > 3 else ""
            ans3 = r[4].strip() if len(r) > 4 else ""
            ans4 = ""  # 依規定 Answer 4 固定為空白
            time_limit = "20"
            correct_ans = "1"
            question_rows.append([q_num, q_text, ans1, ans2, ans3, ans4, time_limit, correct_ans])

    # 若未成功解析出足夠題目（至少 10 題），表示格式不符
    if len(question_rows) < 10:
        return ""

    # 5. 輸出符合 Blooket 標準規範的 CSV
    out = io.StringIO()
    # 首列固定輸出 "Blooket Import Template",,,,,,,
    out.write('"Blooket Import Template",,,,,,,\n')
    writer = csv.writer(out, lineterminator="\n")
    # 第二列標題列
    writer.writerow(["Question #", "Question Text", "Answer 1", "Answer 2", "Answer 3", "Answer 4", "Time Limit (sec)", "Correct Answer(s)"])
    writer.writerows(question_rows)
    return out.getvalue().strip()


def build_junior_live_quiz_prompt(words_text, filename="JW15T.csv"):
    """
    國中組週日總複習連線考題（50 題，JWXXT.csv）
    """
    _, parsed_words = slide_builder.parse_input_words(words_text)
    if not parsed_words:
        return "", []

    vocab_lines = []
    for item in parsed_words:
        w = item["word"]
        zh = item["posChinese"]
        col = ""
        if item["collocation"]["en"]:
            col = f"{item['collocation']['en']} ({item['collocation']['cn']})"
            if item["collocation"]["extraEn"]:
                col += f" / {item['collocation']['extraEn']} ({item['collocation']['extraCn']})"
        vocab_lines.append(f"{w}\t{zh}\t{col}")

    vocab_block = "\n".join(vocab_lines)
    total_q = len(parsed_words)

    prompt = f"""你是一位專業的國中英語教材設計師。我會提供 {total_q} 個英文單字、中文意思與搭配詞。請根據這些單字，嚴格遵守以下規則產出 {total_q} 題 CSV 表格。（檔名：{filename}）。

**【題目與格式規範】**
1. 表格第一列第一欄固定為："Blooket Import Template"，其餘欄位留空。
2. 第二列為欄位標題：`Question #` | `Question Text` | `Answer 1` | `Answer 2` | `Answer 3` | `Answer 4` | `Time Limit (sec)` | `Correct Answer(s)`
3. 每題設定：`Time Limit (sec)` 設為 20，`Correct Answer(s)` 設為 1（Answer 1 永遠為唯一正解），`Answer 4` 保持空白。

**【例句設計與長度限制】**
1. 題幹（Question Text）需根據目標單字的常見搭配詞設計日常語意情境，將目標單字挖空為 ______。
2. 句子用字不得超出國中會考 1200 單字，且全句長度（含空格）嚴格控制在 10 個單字以內。
3. 嚴格防範冠詞暗示：若空格前有冠詞（如 a/an），干擾項首字母之發音必須與正解一致，或直接避開在空格前緊接 a/an。

**【干擾項（Answer 2 & Answer 3）核心防呆規則】**
1. 純英文選項：選項中絕對禁止出現中文。
2. 杜絕文法陷阱：禁止考單複數、時態變化或同義詞辨析，純粹測驗搭配詞與語意邏輯。
3. 零語意爭議（關鍵）：
   - 干擾項放入空格後，在真實日常英文中必須是「語意完全荒謬、邏輯不通、不可能存在」的搭配。
   - 絕對禁止使用「雖然不符合特定情境，但字面/日常生活中完全說得通」的單字（例如：在 wear a black ______ 中不可給 ring、watch 等可穿戴物；在修飾 friend/student 時不可給 short, thin, fat, smart 等合法身體特徵或特質詞）。
   - 若優先選用清單內單字無法達成上述「絕對荒謬」的效果，必須直接採用清單外的基礎名詞或抽象詞（如：Saturday, kitchen, banana, table）以確保零爭議。
4. 絕對禁止在多道題目中重複使用相同的錯誤選項，確保每題的干擾項具備高度獨立性與語意干擾效果。

【單字資料內容】
{vocab_block}

【重要輸出規範】：
請將完整的 {total_q} 題 CSV 表格內容直接在對話框中用 ```csv 與 ``` 代碼區塊包覆輸出，請勿開啟或使用 Canvas 模式，亦請勿輸出任何多餘的解釋文字。請開始生成。"""

    return prompt, parsed_words


def generate_elem_offline_csv(words_text):
    """
    國小組平日離線考題（60 題，EWXX.csv）：
      Q1-20: 英翻中
      Q21-40: 中翻英
      Q41-60: 聽力題 (Find the correct answer 下面哪一個正確？)
    完全由本機演算法即時生成，零錯誤且選項不重複！
    """
    import csv, io, random

    _, parsed_words = slide_builder.parse_input_words(words_text)
    if not parsed_words:
        return "", []

    # 清洗中文欄位（移除可能附帶的詞性縮寫）
    clean_items = []
    for item in parsed_words:
        w = item["word"].strip()
        zh, _ = slide_builder.clean_zh_and_extract_pos(item["posChinese"])
        zh = zh or item["posChinese"].strip()
        clean_items.append((w, zh))

    n = len(clean_items)
    all_words = [x[0] for x in clean_items]
    all_zhs = [x[1] for x in clean_items]

    rows = []
    q_idx = 1

    # 1. 英翻中 (Q1 ~ Qn)
    for w, zh in clean_items:
        pool = [z for z in all_zhs if z != zh]
        distractors = random.sample(pool, k=min(2, len(pool)))
        while len(distractors) < 2:
            distractors.append("")
        rows.append([str(q_idx), w, zh, distractors[0], distractors[1], "", "20", "1"])
        q_idx += 1

    # 2. 中翻英 (Qn+1 ~ Q2n)
    for w, zh in clean_items:
        pool = [ew for ew in all_words if ew.lower() != w.lower()]
        distractors = random.sample(pool, k=min(2, len(pool)))
        while len(distractors) < 2:
            distractors.append("")
        rows.append([str(q_idx), zh, w, distractors[0], distractors[1], "", "20", "1"])
        q_idx += 1

    # 3. 聽力題 (Q2n+1 ~ Q3n)
    for w, zh in clean_items:
        pool = [ew for ew in all_words if ew.lower() != w.lower()]
        distractors = random.sample(pool, k=min(2, len(pool)))
        while len(distractors) < 2:
            distractors.append("")
        rows.append([str(q_idx), "Find the correct answer 下面哪一個正確？", w, distractors[0], distractors[1], "", "20", "1"])
        q_idx += 1

    out = io.StringIO()
    out.write('"Blooket Import Template",,,,,,,\n')
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["Question #", "Question Text", "Answer 1", "Answer 2", "Answer 3", "Answer 4", "Time Limit (sec)", "Correct Answer(s)"])
    writer.writerows(rows)
    return out.getvalue().strip(), parsed_words


def build_elem_live_quiz_prompt(words_text, filename="EW15T.csv"):
    """
    國小組週一總複習連線考題（20 題，EWXXT.csv）
    """
    _, parsed_words = slide_builder.parse_input_words(words_text)
    if not parsed_words:
        return "", []

    vocab_lines = []
    for item in parsed_words:
        w = item["word"]
        zh = item["posChinese"]
        col = ""
        if item["collocation"]["en"]:
            col = f"{item['collocation']['en']} ({item['collocation']['cn']})"
            if item["collocation"]["extraEn"]:
                col += f" / {item['collocation']['extraEn']} ({item['collocation']['extraCn']})"
        vocab_lines.append(f"{w}\t{zh}\t{col}")

    vocab_block = "\n".join(vocab_lines)
    total_q = len(parsed_words)

    prompt = f"""你是一位專業的國小英語教材設計師。我會提供 {total_q} 個英文單字、中文意思與搭配詞。請根據這些單字，嚴格遵守以下規則產出 CSV 表格（檔名：{filename}）。

**規則：**
1. 請建立一個 {total_q} 題的表格，第一列第一欄為："Blooket Import Template"，其他空白，第二列為欄位標題：`Question #` | `Question Text` | `Answer 1` | `Answer 2` | `Answer 3` | `Answer 4` | `Time Limit (sec)` | `Correct Answer(s)`
2. **所有題目的設定：** `Time Limit (sec)` 設為 **20**，`Correct Answer(s)` 設為 **1**（代表 Answer 1 永遠是正確答案），`Answer 4` 設為空白。
3. **題號 1-{total_q} (搭配詞考題)：**
   - 來源：根據提供的單字的搭配詞設計語意情境例句。
   - Question Text: 將例句中的目標搭配詞挖空變成 ______，並在題目下方附上完整中文翻譯（包含空格處）。
   範例：The sky is getting dark, and ______ that it doesn't rain before we get home.（天色越來越暗了，我希望在我們到家前不要下雨。）
   - Answer 1: [正確的目標搭配詞]
   - Answer 2 & 3 (關鍵規則): **必須使用語意完全錯誤、邏輯不通的國小基礎600單字** (例如: rain, mother, woman ...)。
     - 必須使用語意完全錯誤、邏輯不通的國小基礎600單字或詞組。
     - 選項中絕對禁止出現中文，僅保留純英文選項。
     - 絕對禁止考純文法陷阱（如單複數、時態變化或同義近義詞辨析），重點在於語意邏輯是否合理。
     - 優先使用提供的列表單字/搭配詞作為干擾項；若列表單字放入後語意依然通順，則允許使用列表外的其他基礎英文單字（如：banana、Saturday、kitchen）。
     - 範例：若目標為 natural beauty（自然美景），錯誤選項請給 beauty salon、group work 或 kitchen table 等在該情境下明顯荒謬、不合邏輯的選項。

【單字清單】
{vocab_block}

【重要輸出規範】：
請將完整的 {total_q} 題 CSV 表格內容直接在對話框中用 ```csv 與 ``` 代碼區塊包覆輸出，請勿開啟或使用 Canvas 模式，亦請勿輸出任何多餘的解釋文字。請開始生成。"""

    return prompt, parsed_words


def validate_blooket_csv(csv_text, expected_count=50, check_no_chinese_options=False):
    """
    對生成的 Blooket CSV 進行基礎品質快檢，回傳摘要 dict 供介面呈現。
    """
    import csv, io
    reader = csv.reader(io.StringIO(csv_text))
    rows = [r for r in reader if r and r[0].strip().isdigit()]
    count = len(rows)
    warnings = []

    if expected_count and count != expected_count:
        warnings.append(f"題數為 {count} 題（預期 {expected_count} 題）")

    if check_no_chinese_options:
        cn_rows = []
        for r in rows:
            opts = r[2:5]
            if any(re.search(r'[\u4e00-\u9fa5]', o) for o in opts):
                cn_rows.append(r[0])
        if cn_rows:
            warnings.append(f"第 {', '.join(cn_rows[:5])} 題選項疑含中文")

    return {
        "count": count,
        "ok": len(warnings) == 0,
        "warnings": warnings,
        "summary": f"共 {count} 題・格式正確" + ("" if not warnings else "・⚠️ " + "；".join(warnings)),
    }
