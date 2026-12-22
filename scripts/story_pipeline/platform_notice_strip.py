"""Strip Royal Road / Amazon / platform anti-scrape notices from chapter text.

Bulk translate/polish must not fail Final QA / save on watermarks that
sites inject into chapter HTML. Call on raw ingress and on VI before QA/save.

Patterns require platform boilerplate signals (Royal Road / Amazon + piracy /
support / report wording). Standalone plot uses of "trái phép" or "Amazon"
must NOT match. Prefer removing a notice *span* so neighboring story survives.
"""
from __future__ import annotations

import re
from typing import Iterable

# Whole-line notices only (standalone boilerplate, no neighbor story).
_NOTICE_MAX_CHARS = 600

# Standalone line: optional short glue, notice core, optional short glue — no
# long narrative prefix/suffix (Codex: do not delete neighbor sentences).
_EN_NOTICE_LINE = re.compile(
    r"(?is)^\s*(?:"
    # Optional second "Ensure the author…" boilerplate sentence after RR origin.
    r"(?:This (?:story|content|chapter)\s+)?originates from Royal Road\b"
    r"(?:[^.?!]*[.?!])?(?:\s*Ensure the author gets\b.{0,120})?"
    r"|(?:This (?:story|content|chapter)\s+)?originates from a different website\b.{0,120}"
    r"\bEnsure the author gets\b.{0,80}(?:Royal Road|Patreon|support they deserve|reading it there)\b[^.?!]*(?:[.?!])?"
    r"|Stolen from Royal Road\b[^.?!]*(?:[.?!])?"
    r"|Ensure the author gets (?:credit|the support)\b.{0,80}"
    r"\b(?:Royal Road|Patreon|support they deserve)\b[^.?!]*(?:[.?!])?"
    r"|This (?:story|content|chapter)\b.{0,60}\b(?:stolen|copied|taken|posted)\b.{0,80}"
    r"\b(?:Royal Road|Amazon)\b[^.?!]*(?:[.?!])?"
    r"|unauthorized (?:copy|repost|use|distribution)\b.{0,40}\b(?:Royal Road|Amazon|author)\b[^.?!]*(?:[.?!])?"
    r"|If you (?:are reading|discovered|found) this (?:story|chapter|work)\b.{0,60}"
    r"\b(?:elsewhere|another site|not on Royal Road)\b[^.?!]*(?:[.?!])?"
    r"|Support (?:the|this) author\b.{0,40}\bRoyal Road\b[^.?!]*(?:[.?!])?"
    r"|Did you know this (?:story|chapter)\b.{0,40}\bfrom Royal Road\b[^.?!]*(?:[.?!])?"
    r"|Read (?:the )?(?:original|source)\b.{0,40}\bfree\b.{0,40}\bRoyal Road\b[^.?!]*(?:[.?!])?"
    r"|If you encounter this story on Amazon\b.{0,120}\bReport it\b[^.?!]*(?:[.?!])?"
    r"|A case of (?:literary )?theft\b.{0,80}\b(?:not rightfully on )?Amazon\b.{0,80}"
    r"\b(?:report|violation)\b[^.?!]*(?:[.?!])?"
    r")\s*$"
)

_VI_NOTICE_LINE = re.compile(
    r"(?is)^\s*(?:"
    r"Nội dung này đã bị sử dụng trái phép\b.*\b(?:Royal Road|Amazon)\b.*"
    r"|Sử dụng trái phép\s*:.*\b(?:Amazon|Royal Road|tác giả)\b.*"
    r"|Royal Road\b.{0,100}\b(?:báo cáo|phát hiện|nơi khác|ủng hộ tác giả|bản gốc miễn phí)\b.*"
    r"|(?:đăng|được đăng) trên Amazon\b.{0,80}\b(?:không có sự cho phép|trái phép|Báo cáo)\b.*"
    r"|Bạn có biết câu chuyện này đến từ Royal Road\b.*"
    r"|Đọc bản gốc miễn phí\b.{0,60}\b(?:ủng hộ tác giả|Royal Road)\b.*"
    r"|(?:Cuốn sách|Truyện|Chương) này\b.{0,40}\b(?:ban đầu |đã )?(?:được )?xuất bản trên Royal Road\b.*"
    r"|xuất bản trên Royal Road\b.{0,80}\b(?:ghé|trải nghiệm|ủng hộ|báo cáo)\b.*"
    r"|Hãy ghé (?:qua|lại) (?:đó|Royal Road)\b.{0,60}\b(?:trải nghiệm|ủng hộ)\b.*"
    r"|ủng hộ tác giả\b.{0,80}\bRoyal Road\b.*"
    r"|đọc (?:truyện|tiểu thuyết).{0,40}\bRoyal Road\b.{0,60}\b(?:bản sao|trộm|công nhận|tác giả)\b.*"
    r"|(?:truy cập|Đọc (?:nó|truyện)?)\b.{0,40}\bRoyal Road\b.{0,80}\b(?:đọc|tác giả|công nhận|ủng hộ)\b.*"
    r"|Thích cuốn tiểu thuyết này\??\b.{0,40}\bRoyal Road\b.*"
    r"|Royal Road\b.{0,60}\b(?:bản sao trộm|được công nhận|nhiều tác phẩm)\b.*"
    r"|(?:Bản truyện|Truyện|Chương|Nội dung) này\b.{0,60}\b(?:thu thập|lấy đi|đăng tải)\b.{0,40}\btrái phép\b.*"
    r"|thu thập trái phép\b.{0,100}\b(?:Amazon|tác giả|Báo cáo)\b.*"
    r"|(?:được )?(?:lấy đi|đăng tải)\b.{0,40}\bkhông có sự cho phép của tác giả\b.*"
    r"|Nội dung này được lấy đi mà không có sự cho phép\b.*\bBáo cáo nếu phát hiện\b.*"
    r"|Nội dung đã được lấy đi mà không có sự cho phép\b.*\bBáo cáo\b.*"
    r"|Bản truyện này được lấy đi mà không có sự cho phép\b.*\bBáo cáo\b.*"
    r"|(?:được )?lấy đi mà không có sự cho phép\b.{0,80}\bBáo cáo\b.*"
    r"|Xin (?:vui lòng )?báo lại\b.{0,80}\b(?:lấy đi|đăng tải)\b.{0,40}\bkhông có sự cho phép(?: của tác giả)?\b.*"
    r"|(?:Tác giả đã )?bị trích dẫn sai\b.{0,100}\b(?:Amazon|Báo cáo|báo cáo)\b.*"
    r"|báo cáo bất kỳ\b.{0,80}\b(?:Amazon|câu chuyện này|lần xuất hiện)\b.*"
    r"|không có sự cho phép của tác giả\b.{0,80}\b(?:Báo cáo|Xin báo cáo|Amazon)\b.*"
    r"|(?:đăng tải|lấy đi).{0,60}\bkhông có sự cho phép của tác giả\b.{0,40}\bXin báo cáo\b.*"
    r"|Xin lưu ý rằng.{0,40}\b(?:đăng tải|lấy đi)\b.{0,60}\bkhông có sự cho phép của tác giả\b.*"
    r"|Bài viết này cũng được đăng ở nơi khác\b.*"
    r"|đăng ở nơi khác bởi tác giả\b.{0,80}\b(?:phiên bản chính thống|đọc)\b.*"
    r"|Hãy giúp (?:họ|tác giả) bằng cách đọc phiên bản chính thống\b.*"
    r"|(?:Đây là một )?lưu ý từ tác giả\b.*\b(?:phiên bản chính thống|ủng hộ)\b.*"
    r"|Hãy (?:giúp|hỗ trợ).{0,40}\b(?:đọc|xem|tìm).{0,40}\bphiên bản chính thống\b.*"
    r"|phiên bản chính thống\b.{0,60}\b(?:ủng hộ|tác giả|Royal Road|nền tảng)\b.*"
    r"|Thích truyện này\??\b.{0,40}\bphiên bản chính thống\b.*"
    r"|(?:Bạn có thể đang )?đọc một bản sao bị đánh cắp\b.*\b(?:Royal Road|phiên bản chính thống)\b.*"
    r"|bản sao bị đánh cắp\b.{0,80}\b(?:Royal Road|phiên bản chính thống)\b.*"
    r"|Hãy hỗ trợ tác giả bằng cách tìm kiếm bản xuất bản gốc\b.*"
    r"|bản xuất bản gốc của tiểu thuyết này\b.*"
    r"|Cuốn sách này thực ra thuộc về một nền tảng khác\b.*"
    r"|thuộc về một nền tảng khác\b.{0,80}\b(?:trải nghiệm|tìm nó)\b.*"
    r"|Truyện này được đăng tải trên một trang web khác\b.*"
    r"|Cuốn sách này được đăng tải trên một nền tảng khác\b.*"
    r"|đăng tải trên một (?:trang web|nền tảng) khác\b.{0,80}\b(?:ủng hộ|phiên bản chính thống|đọc)\b.*"
    r"|(?:Truyện|Bản truyện)\b.{0,40}\b(?:lấy trộm|đăng)\b.{0,20}\btrái phép\b.*\bAmazon\b.*"
    r"|lấy trộm trái phép\b.*\bAmazon\b.*\bbáo cáo\b.*"
    r"|đăng trái phép\b.*\bAmazon\b.*"
    r"|Đọc tiểu thuyết này trên Royal Road\b.*"
    r"|Hãy ủng hộ.{0,60}\btác giả.{0,80}\b(?:Đọc|đọc).{0,40}\bRoyal Road\b.*"
    r"|ủng hộ.{0,60}\btác giả.{0,40}\bRoyal Road\b.*"
    r"|(?:Đoạn văn|Nội dung|Bản truyện) này được trích từ Royal Road\b.*"
    r"|được trích từ Royal Road\b.{0,100}\b(?:phiên bản gốc|ủng hộ|tác giả)\b.*"
    r"|phiên bản gốc\b.{0,40}\b(?:Royal Road|tại đó)\b.*"
    r"|tìm thấy.{0,40}\bAmazon\b.{0,80}\b(?:lấy đi|đồng ý của tác giả|báo cáo)\b.*"
    r"|Amazon\b.{0,60}\b(?:đánh cắp|bị đánh cắp)\b.*\bbáo cáo\b.*"
    r"|ủng hộ.{0,40}\bRoyal Road\b.{0,80}\b(?:không thể|xảy ra)\b.*"
    r"|đăng.{0,40}\b(?:ba lần mỗi tuần|thứ Hai).{0,80}\bRoyal Road\b.*"
    r"|(?:Nếu bạn )?(?:thấy|đọc|phát hiện).{0,40}\b(?:truyện|nội dung|đoạn).{0,40}\bAmazon\b.*\b(?:trộm|báo cáo|vi phạm)\b.*"
    r"|Amazon\b.{0,60}\b(?:đã bị trộm|bị trộm)\b.*\b(?:[Bb]áo cáo|vi phạm)\b.*"
    r"|Nếu bạn thấy.{0,40}\bAmazon\b.*\b(?:đã bị trộm|bị trộm|báo cáo)\b.*"
    r"|(?:Truyện này được )?đăng tải mà không có sự cho phép\b.*\bAmazon\b.*"
    r"|Sử dụng nội dung chưa được phép\b.*\bAmazon\b.*"
    r"|thấy nội dung này trên Amazon\b.*\bbáo cáo\b.*"
    r"|(?:đã )?bị đánh cắp\b.*\bAmazon\b.*\bbáo cáo\b.*"
    r"|Được lấy đi khỏi nguồn gốc ban đầu\b.*\bAmazon\b.*"
    r"|(?:Chuyện này )?không nên xuất hiện trên Amazon\b.*\bbáo(?: cáo| ngay)\b.*"
    r"|(?:Một )?trường hợp trộm cắp(?: văn học)?\b.*\bkhông thuộc về Amazon\b.*\b(?:báo cáo|vi phạm)\b.*"
    r"|không thuộc về Amazon\b.{0,80}\b(?:báo cáo|vi phạm|phát hiện)\b.*"
    # Abuse paraphrase requires Amazon report signal (Codex: no standalone).
    r"|(?:Câu chuyện này )?đã bị lạm dụng\b.*\bbáo cáo trên Amazon\b.*"
    r")\s*$"
)

# Inline spans: remove notice only; keep neighbor story on the same line.
_NOTICE_SPANS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?i)\bThis story originates from Royal Road\b[^.?!\n]*(?:[.?!])?"
    ),
    re.compile(
        r"(?i)\bThis story originates from a different website\b[^.?!\n]{0,160}"
        r"(?:[.?!])?\s*Ensure the author gets\b[^.?!\n]*(?:[.?!])?"
    ),
    re.compile(
        r"(?i)\bEnsure the author gets\b[^.?!\n]{0,120}"
        r"(?:credit|support|Royal Road|Patreon|reading it there)[^.?!\n]*(?:[.?!])?"
    ),
    re.compile(
        r"(?i)\bEnsure the author gets the support they deserve\b[^.?!\n]*(?:[.?!])?"
    ),
    re.compile(
        r"(?i)\bIf you encounter this story on Amazon\b[^.?!\n]*(?:[.?!])?"
    ),
    re.compile(
        r"(?i)\bA case of (?:literary )?theft\b[^.?!\n]{0,100}\bAmazon\b[^.?!\n]*(?:[.?!])?"
    ),
    re.compile(
        r"(?i)\bStolen from Royal Road\b[^.?!\n]*(?:[.?!])?"
    ),
)

# Final-QA demotion: platform/boilerplate evidence required (Codex finding 5).
_NOTICE_ISSUE = re.compile(
    r"(?is)(?:"
    r"originates from royal road|stolen from royal road|"
    r"unauthorized content notice|anti-?scrape|anti-?piracy|platform (?:notice|watermark|boilerplate)|"
    r"nội dung này đã bị sử dụng trái phép|sử dụng trái phép\s*:|"
    r"đến từ royal road|đọc bản gốc miễn phí|ủng hộ tác giả.{0,40}royal road|"
    r"xuất bản trên royal road|ghé qua đó.{0,40}trải nghiệm|"
    r"thu thập trái phép.{0,60}(?:amazon|royal road)|"
    r"không có sự cho phép của tác giả.{0,40}(?:báo cáo|amazon)|"
    r"nội dung này được lấy đi mà không có sự cho phép|lấy đi mà không có sự cho phép.{0,40}báo cáo nếu phát hiện|"
    r"bị trích dẫn sai.{0,40}amazon|báo cáo bất kỳ.{0,40}amazon|"
    r"ensure the author gets|did you know this (?:story|chapter).{0,40}royal road|"
    r"bài viết này cũng được đăng ở nơi khác|"
    r"hãy giúp (?:họ|tác giả) bằng cách đọc phiên bản chính thống|"
    r"trường hợp trộm cắp(?: văn học)?.{0,80}không thuộc về amazon|"
    r"không thuộc về amazon.{0,40}(?:báo cáo|vi phạm)|"
    r"báo cáo trên amazon|đã bị lạm dụng.{0,40}amazon"
    r")"
)


def is_platform_notice_line(line: str) -> bool:
    s = (line or "").strip()
    if not s or len(s) < 20 or len(s) > _NOTICE_MAX_CHARS:
        return False
    return bool(_EN_NOTICE_LINE.match(s) or _VI_NOTICE_LINE.match(s))


def is_platform_notice_issue(text: str) -> bool:
    """True only for Final QA descriptions about platform watermarks."""
    return bool(_NOTICE_ISSUE.search(text or ""))


def _strip_notice_spans(line: str) -> tuple[str, int]:
    out = line
    removed = 0
    for pat in _NOTICE_SPANS:
        out2, n = pat.subn("", out)
        if n:
            out = out2
            removed += n
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\s+([.,;:!?])", r"\1", out)
    return out.strip(), removed


def _split_sentences(line: str) -> list[str]:
    parts = re.split(r"(?<=[.!?。…])\s+", (line or "").strip())
    return [p for p in parts if p.strip()]


def _strip_line_preserving_story(line: str) -> tuple[str, int]:
    """Drop notice sentences/spans; never delete trailing narrative on the line."""
    s = line or ""
    if not s.strip():
        return s, 0

    # Span first (may cover multi-sentence boilerplate on one physical line).
    # Continue classifying any remainder (Codex: don't leave support-author residue).
    cleaned, n_span = _strip_notice_spans(s)
    if n_span and not cleaned.strip():
        return "", n_span
    s = cleaned if n_span else s

    # Multi-sentence: drop notice sentences / consecutive notice pairs; keep story.
    sents = _split_sentences(s)
    if len(sents) > 1:
        kept: list[str] = []
        removed = 0
        i = 0
        while i < len(sents):
            # Prefer single-sentence notice so trailing story is kept (Codex).
            if is_platform_notice_line(sents[i]):
                removed += 1
                i += 1
                continue
            # Pair only when first alone is incomplete boilerplate + short CTA tail.
            if i + 1 < len(sents):
                nxt = sents[i + 1].strip()
                pair = f"{sents[i]} {nxt}".strip()
                if (
                    len(nxt) <= 120
                    and re.search(
                        r"(?i)\b(?:báo cáo|ensure the author|ủng hộ|phiên bản "
                        r"(?:chính thống|gốc)|royal road|amazon)\b",
                        nxt,
                    )
                    and is_platform_notice_line(pair)
                ):
                    removed += 1
                    i += 2
                    continue
            kept.append(sents[i].strip())
            i += 1
        if removed or n_span:
            return " ".join(kept), removed + n_span
        return s, 0

    if is_platform_notice_line(s.strip()):
        return "", 1 + n_span
    return s, n_span


def strip_platform_notices(text: str) -> tuple[str, int]:
    """Remove notice paragraphs/spans. Neighbor story on the same line is kept."""
    if not text or not text.strip():
        return text or "", 0

    parts = re.split(r"(\n\s*\n)", text)
    out: list[str] = []
    removed = 0
    for part in parts:
        if part is None:
            continue
        if re.fullmatch(r"\n\s*\n", part or ""):
            out.append(part)
            continue
        lines = part.split("\n")
        kept: list[str] = []
        for line in lines:
            cleaned, n = _strip_line_preserving_story(line)
            if n:
                removed += n
                if cleaned.strip():
                    kept.append(cleaned)
                continue
            kept.append(line)
        # ponytail: no whole-block wipe — multi-line join can swallow narrative.
        block = "\n".join(kept).strip("\n")
        out.append(block if kept else "")

    cleaned = "".join(out)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if text.endswith("\n") and cleaned:
        cleaned += "\n"
    return cleaned, removed


def strip_platform_notices_many(texts: Iterable[str]) -> list[str]:
    return [strip_platform_notices(t)[0] for t in texts]
