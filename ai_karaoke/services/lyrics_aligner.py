"""Lyric TIMING: forced alignment of known text, else Whisper transcription.

Output lyrics.json: [{start, end, text, words: [{word, start, end}]}]; words keep leading
spaces so CJK and Latin text both join correctly. Text comes from services.lyrics_source
(pasted > online > none). Known text is aligned by services.mms_align, or by stable-ts
(repaired with LRC anchors by services.anchored_align) for scripts MMS can't read or when
MMS loses the voice. LRC timed past the end of the audio (another version) is aligned as
plain text. Glitches are cleaned up by services.word_timing before saving.
"""
import json
import logging
from pathlib import Path
import re
import tempfile

import soundfile as sf

from config import LYRICS_FILE, VOCALS_FILE, free_vram
from core import cache_manager, settings
from services import anchored_align, lrclib, lyrics_source, mms_align, sponsorblock, vocal_activity, word_timing
from services.song_names import build_query

log = logging.getLogger(__name__)

# Phrases Whisper invents over music/silence (learned from subtitled videos), not sung lyrics
_HALLUCINATIONS = re.compile(r"^(thank you( for watching)?|thanks for watching|please subscribe|you|"
                             r"продолжение следует|спасибо за просмотр|субтитры .*|редактор субтитров .*|"
                             r"корректор .*)[.!…\s]*$",
                             re.IGNORECASE)
# Pure hyphenated/stretched vocalizations ("о-о-о-о-о", "А-а-а-а-а...") with no real words
_VOCALIZE = re.compile(r"^[\s.,…!?\-–—]*(?:[аоуэиыяеёюaeiouyхh]+[\-–—]+){3,}[аоуэиыяеёюaeiouyхh\s.,…!?\-–—]*$",
                       re.IGNORECASE)


def _run_with_model(step, *args):
    """Load the Whisper model, run one step, then release it (strict 6 GB VRAM)."""
    import torch  # import first: puts torch's cuDNN/cuBLAS DLLs on the search path
    import stable_whisper

    model, on_gpu = None, torch.cuda.is_available()
    try:
        model = stable_whisper.load_faster_whisper(
            settings.get("whisper_model"), device="cuda" if on_gpu else "cpu",
            compute_type=settings.get("whisper_compute") if on_gpu else "int8")
        return step(model, *args)
    finally:
        del model
        free_vram()


def _plain(result) -> list[dict]:
    """stable-ts result -> [{"words": [{word, start, end}]}], one entry per segment."""
    return [{"words": [{"word": w.word, "start": w.start, "end": w.end} for w in (seg.words or [])]}
            for seg in (result.segments if result else [])]


def _align(model, vocals: str, lines, regions, loud=()):
    text = "\n".join(t for _, t in lines)
    language = lyrics_source.detect_language(text)
    try:  # original_split keeps one segment per lyric line
        result = model.align(vocals, text, language=language, original_split=True,
                             failure_threshold=settings.get("align_failure_threshold"))
    except Exception as exc:
        log.warning("Global alignment failed: %s", exc)
        result = None
    segments = _plain(result)
    if lyrics_source.timed(lines):  # LRC anchors: redo every line that strayed from its timestamp
        repaired = anchored_align.repair(model, vocals, segments, lines, regions, language)
        # Safety net: keep whichever version lines up better with the actual singing
        badness = lambda segs: sum(list(vocal_activity.timing_quality(segs, regions, loud=loud).values())[:2])  # noqa: E731
        if not any(s["words"] for s in segments) or badness(repaired) < badness(segments):
            return repaired
        log.info("Kept the global alignment: it matches the vocals better than the repair")
    return segments if any(s["words"] for s in segments) else None


def _align_known(vocals: str, lines, regions, loud=(), start_time: float = 0.0):
    """MMS first (does not drift on repetitive or half-spoken songs), else stable-ts."""
    aligned = mms_align.align(vocals, lines, start_time=start_time) if settings.get("lyrics_aligner") == "mms" else None
    if aligned and not vocal_activity.timing_quality(_to_segments(aligned, drop_dense=False), regions, loud=loud)["poor"]:
        return aligned, "mms"
    if settings.get("lyrics_aligner") == "mms":
        log.info("MMS could not align these lyrics%s: using stable-ts", " well" if aligned else "")
    return _run_with_model(_align, vocals, lines, regions, loud), "stable-ts"


def _infer_language(title: str, channel: str, meta: dict) -> str | None:
    """Best-effort Whisper language hint from metadata or non-Latin title/channel script."""
    lang = (meta.get("language") or "").strip().lower()
    if lang and lang != "en":
        return lang
    text = f"{title} {channel}"
    if any("\u0400" <= ch <= "\u04ff" for ch in text):
        return "ru"
    if any("\u3040" <= ch <= "\u30ff" for ch in text):
        return "ja"
    if any("\uac00" <= ch <= "\ud7af" for ch in text):
        return "ko"
    return None


def _shift_raw(raw: list[dict], offset: float) -> list[dict]:
    if not offset:
        return raw
    return [{"words": [{**w, "start": w["start"] + offset, "end": w["end"] + offset} for w in seg["words"]]}
            for seg in raw]


def _transcribe_slice(model, audio_path: str, language: str | None, prompt: str | None,
                      vad: bool, **extra) -> list[dict]:
    transcribe = getattr(model, "transcribe_stable", None) or model.transcribe
    kwargs = {
        "word_timestamps": True,
        "vad": vad,
        "condition_on_previous_text": settings.get("condition_on_previous_text"),
        **extra,
    }
    if vad:
        kwargs.setdefault("vad_threshold", 0.25)
    if language:
        kwargs["language"] = language
    if prompt:
        kwargs["initial_prompt"] = prompt
    result = transcribe(audio_path, **kwargs)
    return _plain(result.split_by_gap(0.8).split_by_length(max_chars=48))


def _transcribe(model, vocals: str, regions=(), loud=(), duration: float | None = None,
                language: str | None = None, prompt: str | None = None) -> list[dict]:
    """Transcribe vocals with a relaxed VAD pass, then recover any missed loud vocal stretches."""
    segments = _to_segments(
        _transcribe_slice(model, vocals, language=language, prompt=prompt, vad=True),
        drop_dense=True, regions=regions,
    )
    missing = [span for span in vocal_activity.unmatched(loud, segments) if span[1] - span[0] >= 3.0]
    if not missing:
        return segments
    data, sr = sf.read(vocals, dtype="float32", always_2d=True)
    total_dur = duration or len(data) / sr
    with tempfile.TemporaryDirectory() as tmpdir:
        for idx, (s, e) in enumerate(missing):
            win_start = max(0.0, s - 0.4)
            win_end = min(total_dur, e + 0.4)
            chunk = data[int(win_start * sr): int(win_end * sr)]
            if len(chunk) < sr * 0.5:
                continue
            wav_path = str(Path(tmpdir) / f"chunk_{idx}.wav")
            sf.write(wav_path, chunk, sr)
            raw = _transcribe_slice(
                model, wav_path, language=language, prompt=prompt, vad=False,
                no_speech_threshold=0.85, log_prob_threshold=-1.5,
            )
            recovered = _to_segments(_shift_raw(raw, win_start), drop_dense=True, regions=regions)
            for seg in recovered:
                if not any(seg["start"] < ex["end"] - 0.1 and seg["end"] > ex["start"] + 0.1 for ex in segments):
                    segments.append(seg)
    segments.sort(key=lambda seg: seg["start"])
    return segments


def _merge_pair(left: dict, right: dict) -> dict:
    words = list(left["words"])
    for idx, word in enumerate(right["words"]):
        w = dict(word)
        if idx == 0 and words and not w["word"].startswith(" ") and not words[-1]["word"].endswith((" ", "-")):
            w["word"] = " " + w["word"]
        words.append(w)
    text = "".join(w["word"] for w in words).strip()
    return {"start": words[0]["start"], "end": words[-1]["end"], "text": text, "words": words}


def _clean_transcribed_segments(segments: list[dict], loud=()) -> list[dict]:
    """Drop quiet backing-vocal interjections and merge 1-2 word fragments into adjacent lines
    so they don't break phrases or invert the alternating 2-row karaoke display."""
    if not segments:
        return []
    kept = []
    for seg in segments:
        is_tiny = len(seg["words"]) <= 2 and (seg["end"] - seg["start"]) < 2.0
        if is_tiny and loud and vocal_activity.vocal_fraction(seg["start"], seg["end"], loud) < 0.25:
            log.info("Dropping quiet interjection (%.1f-%.1fs): %s", seg["start"], seg["end"], seg["text"])
            continue
        kept.append(seg)

    merged: list[dict] = []
    i = 0
    while i < len(kept):
        seg = kept[i]
        is_short = (len(seg["words"]) <= 2 or len(seg["text"]) < 12) and (seg["end"] - seg["start"]) <= 3.0
        if is_short:
            nxt = kept[i + 1] if i + 1 < len(kept) else None
            if nxt and (nxt["start"] - seg["end"]) <= 2.5 and len(seg["text"]) + 1 + len(nxt["text"]) <= 56:
                kept[i + 1] = _merge_pair(seg, nxt)
                i += 1
                continue
            prev = merged[-1] if merged else None
            if prev and (seg["start"] - prev["end"]) <= 1.2 and len(prev["text"]) + 1 + len(seg["text"]) <= 56:
                merged[-1] = _merge_pair(prev, seg)
                i += 1
                continue
        merged.append(seg)
        i += 1
    return word_timing.reflow_lines(merged)


def _to_segments(raw: list[dict], drop_dense: bool, regions=()) -> list[dict]:
    """drop_dense (transcriptions): skip lines sung impossibly fast, stock phrases, and
    lines over silence — all signs of a Whisper hallucination."""
    segments = []
    for seg in raw:
        words = [{"word": w["word"], "start": round(w["start"], 3), "end": round(w["end"], 3)}
                 for w in seg["words"] if w["word"].strip()]
        if not words:
            continue
        text = "".join(w["word"] for w in words).strip()
        start, end = words[0]["start"], words[-1]["end"]
        silent = bool(regions) and vocal_activity.vocal_fraction(start, end, regions) < 0.2
        if drop_dense and (len(text) > settings.get("max_chars_per_sec") * max(end - start, 0.1) or silent
                           or _HALLUCINATIONS.match(text) or _VOCALIZE.match(text)):
            log.info("Dropping implausible line (%.1fs%s): %s", end - start, ", silent" if silent else "", text)
            continue
        segments.append({"start": start, "end": end, "text": text, "words": words})
    return segments


def generate_lyrics(song_id: str, title: str, channel: str = "") -> dict:
    """Write lyrics.json for a separated song. Returns {source, lines, timing}."""
    target = cache_manager.song_file(song_id, LYRICS_FILE)
    vocals = cache_manager.song_file(song_id, VOCALS_FILE)
    if not vocals.is_file():
        raise FileNotFoundError(f"Missing {VOCALS_FILE} for {song_id}")
    try:  # CPU-only; needed before alignment for the anchor offset and quality checks
        vocal_map = vocal_activity.map_for(song_id)
    except Exception as exc:  # a missing map only costs the QA extras
        log.warning("Vocal map failed for %s: %s", song_id, exc)
        vocal_map = {"regions": [], "loud": []}
    regions = vocal_map["regions"]
    duration = sf.info(str(vocals)).duration

    meta = cache_manager.read_meta(song_id)
    intro_end = meta.get("intro_end")
    if intro_end is None:
        intro_end = sponsorblock.get_intro_end(song_id)
        if intro_end is not None:
            cache_manager.update_meta(song_id, intro_end=intro_end)

    # Pasted lyrics win; otherwise search online (network first, GPU stays free)
    raw, origin = lyrics_source.load_user(song_id), "user"
    if not raw:
        raw, origin = lyrics_source.online_for(song_id, title, channel, duration), "synced"
    lines = lyrics_source.parse_lines(raw) if raw else []

    # If the video has an intro skit before the music, but the LRC was timed to the studio cut:
    start_time = float(intro_end or 0.0)
    if start_time >= 3.0 and lyrics_source.timed(lines):
        first_t = lines[0][0] or 0.0
        if first_t < start_time - 5.0:
            log.info("Shifting studio LRC by +%.1fs for video intro on %s", start_time, song_id)
            lines = [(round(t + start_time, 3), text) for t, text in lines]
    if lyrics_source.timed(lines) and not lrclib.fits(raw, duration):
        log.info("LRC of %s outlasts the audio (%.0f s): another version, timestamps ignored", song_id, duration)
        lines = [(None, text) for _, text in lines]
    if not lyrics_source.timed(lines):
        vocal_onset = vocal_activity.first_vocal_onset(vocal_map, start_time)
        if vocal_onset > start_time:
            log.info("Auto-detected vocal onset at %.2fs for %s (start_time was %.2fs)", vocal_onset, song_id, start_time)
            start_time = vocal_onset
    aligned, aligner = _align_known(str(vocals), lines, regions, loud=vocal_map.get("loud", []), start_time=start_time) if lines else (None, None)
    segments = _to_segments(aligned, drop_dense=False) if aligned else []
    timing = vocal_activity.timing_quality(segments, regions, loud=vocal_map.get("loud", []))
    # Plain online text that would not line up: timing beats words for karaoke -> transcribe.
    # The guest's own text is kept (flagged in the library) — they chose it on purpose.
    if not segments or (timing["poor"] and origin == "synced" and not lyrics_source.timed(lines)):
        origin, aligner = "transcribed", "whisper"
        lang = _infer_language(title, channel, meta)
        prompt = build_query(title, channel) or None
        segments = _run_with_model(
            _transcribe, str(vocals), regions, vocal_map.get("loud", []), duration, lang, prompt
        )
        segments = _clean_transcribed_segments(segments, loud=vocal_map.get("loud", []))
        timing = vocal_activity.timing_quality(segments, regions, loud=vocal_map.get("loud", []))
    segments = word_timing.polish(segments, duration, regions)  # after QA: timing reports the raw alignment
    missing = vocal_activity.unmatched(vocal_map["loud"], segments)

    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(segments, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)  # atomic swap: the TV never reads a half-written file

    cache_manager.update_meta(song_id, lyrics_source=origin, aligner=aligner, lyric_lines=len(segments), timing=timing,
                              unmatched_vocals=missing, unmatched_seconds=round(sum(e - s for s, e in missing), 1))
    log.info("Lyrics for %s: %d lines (%s, %s), timing %s, %d sung parts without lyrics",
             song_id, len(segments), origin, aligner, timing, len(missing))
    return {"source": origin, "lines": len(segments), "timing": timing}
