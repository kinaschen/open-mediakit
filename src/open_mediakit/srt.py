import re
import unicodedata
from bisect import bisect_left, bisect_right

# 句末标点（中英文），语速快、停顿少的语音常被识别模型返回成一整句超长文本，
# 靠标点自己再拆一次，字幕才好读
_SENTENCE_END_PATTERN = re.compile(r"[^。！？.!?]+[。！？.!?]?")


def split_word_subtitles(
    words: list[dict], *, protected_phrases=(), preferred_breaks=(), max_chars: int = 20,
    max_duration_ms: int = 5000, pause_ms: int = 450,
) -> list[dict]:
    """Build readable cues at real word boundaries, without inventing word times.

    Width is measured in half-width cells (two cells per Chinese character).
    An indivisible word/brand may exceed a limit; it is never cut at a fake timestamp.
    """
    if not words:
        return []
    limit = max_chars * 2
    preferred_breaks = set(preferred_breaks)

    def compact(text):
        return "".join(text.casefold().split())

    boundaries = [0]
    for word in words:
        boundaries.append(boundaries[-1] + len(compact(word["text"])))
    joined = "".join(compact(word["text"]) for word in words)
    blocked = set()
    phrases = [compact(phrase) for phrase in protected_phrases if compact(phrase)]
    spans = [(m.start(), m.end()) for phrase in phrases
             for m in re.finditer(re.escape(phrase), joined)]
    spans.extend((m.start(), m.end()) for m in re.finditer(
        r"(?:\d+(?:[.,]\d+)*|[零一二两三四五六七八九十百千万亿]+)(?:家|元|个|秒|分钟|小时|年|月|日|%)?",
        joined,
    ))
    for left, right in spans:
        blocked.update(range(bisect_right(boundaries, left), bisect_left(boundaries, right)))
    # Whisper may divide a single English word into multiple tokens.
    for index in range(1, len(words)):
        before, after = words[index - 1]["text"], words[index]["text"]
        if before and after and re.search(r"[A-Za-z0-9]$", before) and re.match(r"[A-Za-z0-9]", after):
            blocked.add(index)
    widths = [0]
    for word in words:
        widths.append(widths[-1] + sum(
            2 if unicodedata.east_asian_width(c) in {"W", "F"} else 1
            for c in word["text"]
        ))
    strong = re.compile(r"[。！？.!?][”’\"']?$")
    weak = re.compile(r"[，,、；;：:][”’\"']?$")
    result, start = [], 0
    total = len(words)
    while start < total:
        candidates = []
        stop = total

        def allowed(end):
            return end not in blocked and (
                end == total or words[end]["begin_time"] > words[start]["begin_time"]
            )

        def rank(end):
            width = widths[end] - widths[start]
            gap = words[end]["begin_time"] - words[end - 1]["end_time"] if end < total else 0
            semantic = (3 if end in preferred_breaks else
                        2 if weak.search(words[end - 1]["text"]) else (1 if gap >= 200 else 0))
            if width < 16:
                semantic = -1
            tail_width = widths[-1] - widths[end]
            short_tail = end < total and tail_width < 16
            return semantic, not short_tail, -abs(width - min(32, limit))

        for end in range(start + 1, total + 1):
            width = widths[end] - widths[start]
            duration = words[end - 1]["end_time"] - words[start]["begin_time"]
            if width > limit or duration > max_duration_ms:
                if candidates:
                    stop = max(candidates, key=rank)
                    break
                if allowed(end):
                    stop = end
                    break
                continue
            if not allowed(end):
                continue
            gap = words[end]["begin_time"] - words[end - 1]["end_time"] if end < total else 0
            if (strong.search(words[end - 1]["text"]) or gap >= pause_ms
                    or (weak.search(words[end - 1]["text"]) and width >= 16)):
                stop = end
                break
            candidates.append(end)
        end_time = words[stop - 1]["end_time"]
        if stop < total:
            end_time = min(end_time, words[stop]["begin_time"])
        result.append({
            "text": "".join(word["text"] for word in words[start:stop]).strip(),
            "begin_time": words[start]["begin_time"], "end_time": end_time,
        })
        start = stop
    return result


def _format_srt_timestamp(ms: int) -> str:
    """把毫秒转换成 SRT 时间码格式 00:00:00,000"""
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def split_long_sentences(sentences: list[dict]) -> list[dict]:
    """
    把没有被识别模型拆开的长句，按句末标点再拆成多句。
    拆出来的每句时间戳按字符数占原句总时长的比例估算分配（不是模型给的精确时间）。
    """
    result = []
    for sentence in sentences:
        fragments = [f for f in _SENTENCE_END_PATTERN.findall(sentence["text"]) if f.strip()]

        if len(fragments) <= 1:
            result.append(sentence)
            continue

        begin_time = sentence["begin_time"]
        end_time = sentence["end_time"]
        total_duration = end_time - begin_time
        total_len = sum(len(f) for f in fragments)

        cursor = float(begin_time)
        for index, fragment in enumerate(fragments):
            if index == len(fragments) - 1:
                fragment_end = float(end_time)
            else:
                fragment_end = cursor + total_duration * len(fragment) / total_len
            result.append({
                "text": fragment,
                "begin_time": round(cursor),
                "end_time": round(fragment_end),
            })
            cursor = fragment_end

    return result


def build_srt(sentences: list[dict]) -> str:
    """
    把按句切分的转写结果拼成标准 SRT 字幕文本。
    sentences 每项形如 {"text": str, "begin_time": int(毫秒), "end_time": int(毫秒)}。
    """
    blocks = []
    for index, sentence in enumerate(sentences, start=1):
        start = _format_srt_timestamp(sentence["begin_time"])
        end = _format_srt_timestamp(sentence["end_time"])
        blocks.append(f"{index}\n{start} --> {end}\n{sentence['text']}")
    return "\n\n".join(blocks)
