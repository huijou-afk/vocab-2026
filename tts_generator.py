import asyncio
import re
from pathlib import Path

try:
    import edge_tts
except ImportError:
    edge_tts = None

DEFAULT_VOICE = "en-US-JennyNeural"
WORD_RATE = "-8%"
SENTENCE_RATE = "-4%"


def safe_slug(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", (text or "").strip().lower()).strip("_")
    return slug[:40] or "item"


async def _generate_single_mp3(
    text: str,
    out_path: Path,
    voice: str,
    rate: str,
    sem: asyncio.Semaphore,
    retries: int = 3,
) -> bool:
    if not text or not text.strip():
        return False
    if out_path.exists() and out_path.stat().st_size > 200:
        return True

    async with sem:
        for attempt in range(1, retries + 1):
            try:
                comm = edge_tts.Communicate(text.strip(), voice, rate=rate)
                await comm.save(str(out_path))
                if out_path.exists() and out_path.stat().st_size > 200:
                    return True
            except Exception as e:
                if attempt == retries:
                    print(f"⚠️ Edge-TTS 失敗 ({out_path.name}): {e}")
                else:
                    await asyncio.sleep(0.8 * attempt)
    return False


async def _generate_batch_async(
    entries: list,
    base_folder: Path,
    slide_stem: str,
    voice: str = DEFAULT_VOICE,
    max_concurrency: int = 6,
) -> dict:
    """
    entries: list of dicts with keys 'word' and 'sentence' (plain strings)
    Returns audio_map: { word: {"word": "audio/<stem>/...", "sentence": "audio/<stem>/..."} }
    """
    audio_dir = base_folder / "audio" / slide_stem
    audio_dir.mkdir(parents=True, exist_ok=True)
    sem = asyncio.Semaphore(max_concurrency)

    audio_map = {}
    tasks = []
    meta = []

    for idx, item in enumerate(entries, 1):
        word = (item.get("word") or "").strip()
        sentence = (item.get("sentence") or "").strip()
        if not word:
            continue

        slug = safe_slug(word)
        w_rel = f"audio/{slide_stem}/{idx:02d}_{slug}_word.mp3"
        s_rel = f"audio/{slide_stem}/{idx:02d}_{slug}_sent.mp3"
        w_path = base_folder / w_rel
        s_path = base_folder / s_rel

        audio_map[word] = {"word": None, "sentence": None}

        tasks.append(_generate_single_mp3(word, w_path, voice, WORD_RATE, sem))
        meta.append((word, "word", w_rel))

        if sentence:
            tasks.append(_generate_single_mp3(sentence, s_path, voice, SENTENCE_RATE, sem))
            meta.append((word, "sentence", s_rel))

    results = await asyncio.gather(*tasks)
    for (word, kind, rel_path), ok in zip(meta, results):
        if ok:
            audio_map[word][kind] = rel_path

    return audio_map


def generate_audio_for_slide(
    entries: list,
    base_folder: Path,
    slide_stem: str,
    voice: str = DEFAULT_VOICE,
    max_concurrency: int = 6,
    log_cb=None,
) -> dict:
    """
    同步封裝：為單份投影片的所有單字與例句生成 Edge-TTS MP3，並回傳 audio_map。
    entries 接受:
      - slide_builder.parse_input_words() 的 parsed_words 格式 (sentence 為 dict {'en': ..., 'cn': ...})
      - 或簡易格式 {'word': ..., 'sentence': '...'}
    """
    if edge_tts is None:
        if log_cb:
            log_cb("⚠️ 尚未安裝 edge-tts 套件，跳過 MP3 生成（將使用瀏覽器內建語音）。")
        return {}

    normalized = []
    for item in entries:
        w = (item.get("word") or "").strip()
        sen = item.get("sentence", "")
        if isinstance(sen, dict):
            sen = sen.get("en", "")
        normalized.append({"word": w, "sentence": (sen or "").strip()})

    if not normalized:
        return {}

    if log_cb:
        log_cb(f"🔊 正在透過 Edge-TTS ({voice}) 生成 {len(normalized)} 組單字與例句 MP3 音檔...")

    loop = asyncio.new_event_loop()
    try:
        asyncio.set_event_loop(loop)
        audio_map = loop.run_until_complete(
            _generate_batch_async(
                normalized,
                Path(base_folder),
                slide_stem,
                voice=voice,
                max_concurrency=max_concurrency,
            )
        )
    finally:
        loop.close()

    count = sum(
        (1 if v.get("word") else 0) + (1 if v.get("sentence") else 0)
        for v in audio_map.values()
    )
    if log_cb:
        log_cb(f"✅ 已完成 {count} 個真人語音 MP3（儲存於 {Path(base_folder).name}/audio/{slide_stem}/）！")

    return audio_map
