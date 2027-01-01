#!/usr/bin/env python3
"""decks.py <course dir>: study deck per video lesson - Strata (local Qwen4) turns the timestamped Whisper
transcript into slide content (JSON); this script adds a video frame per slide and renders
<video base>.slides.pptx + .slides.pdf next to the video.

Skips silent videos (empty transcript) and lessons that already have a .slides.pdf."""
import os, re, subprocess, sys, tempfile, time, shutil
import common

from pptx import Presentation
from pptx.util import Inches, Pt, Emu
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE


NAVY, TEAL, INK, GREY, PAPER = RGBColor(0x14, 0x22, 0x3a), RGBColor(0x1f, 0x9e, 0x8f), RGBColor(0x22, 0x26, 0x2e), RGBColor(0x6b, 0x72, 0x80), RGBColor(0xf6, 0xf7, 0xf9)
FONT = "DejaVu Sans"

SYS = """You turn one video lesson of a professional futures day-trading course (order flow, price ladder / DOM, footprint, tape reading, volume profile; futures such as ES, NQ, crude, gold, Bund, Bobl, Euro Stoxx, Treasuries, FX) into a study slide deck that accompanies the video.
The input is an automatic transcript with [mm:ss] or [h:mm:ss] timestamps; it may misspell jargon ("Bun" = Bund, "Bobble" = Bobl). Fix such errors silently.
Rules:
- Follow the lesson's own order. Each slide covers one section of the video; "time" is the timestamp (copied from the transcript) where that section starts.
- Slide titles are short (max 7 words). Bullets are concrete and self-contained (max 18 words each, 3-5 per slide): rules, conditions, numbers, examples, what to look for on the ladder/chart. No filler like "the speaker explains".
- "notes": 2-4 sentences expanding the slide for revision, in plain English.
- "terms": the important jargon of this lesson with a one-line meaning.
- "review": questions a trader should be able to answer after the lesson, each with a short answer.
Reply with JSON only, exactly this shape:
{"title": str, "subtitle": str, "slides": [{"title": str, "time": "mm:ss", "bullets": [str], "notes": str}], "terms": [{"term": str, "meaning": str}], "review": [{"q": str, "a": str}]}"""


def ts(sec):
    sec = int(sec)
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def parse_ts(t):
    p = [int(x) for x in re.findall(r"\d+", t)]
    if not p: return 0
    if len(p) == 3: return p[0] * 3600 + p[1] * 60 + p[2]
    if len(p) == 2: return p[0] * 60 + p[1]
    return p[0]


def srt_blocks(path, span=30):
    """SRT -> [(start_sec, text)] merged into ~span-second blocks."""
    raw = open(path, errors="ignore").read()
    cues = re.findall(r"(\d+):(\d+):(\d+)[,.]\d+ --> [^\n]+\n(.*?)(?:\n\n|\Z)", raw, re.S)
    blocks, cur, start = [], [], None
    for h, m, s, txt in cues:
        t = int(h) * 3600 + int(m) * 60 + int(s)
        if start is None: start = t
        if t - start >= span and cur:
            blocks.append((start, " ".join(cur))); cur, start = [], t
        cur.append(" ".join(txt.split()))
    if cur: blocks.append((start, " ".join(cur)))
    return blocks


def ask(ctx, transcript, n_slides):
    def deck(text):
        d = common.parse_json(text)
        if not d.get("slides"): raise ValueError("no slides")
        return d
    user = f"{ctx}\nMake about {n_slides} content slides, 6-10 terms, 4-6 review questions.\n\nTranscript:\n{transcript}"
    return common.ask(SYS, user, 12000, deck)


def content(ctx, blocks, dur):
    """One request; long lessons (> ~9k words) in time-ordered parts, merged."""
    words = sum(len(t.split()) for _, t in blocks)
    parts = max(1, -(-words // 9000))
    per = -(-len(blocks) // parts)
    total = max(5, min(16, round(dur / 240) + 4)) if dur else 8
    deck = None
    for i in range(parts):
        chunk = blocks[i * per:(i + 1) * per]
        text = "\n".join(f"[{ts(s)}] {t}" for s, t in chunk)
        pc = ctx + (f"\nThis is part {i + 1} of {parts} of the transcript; make slides for this part only." if parts > 1 else "")
        d = ask(pc, text, max(3, round(total / parts)))
        if deck is None: deck = d
        else:
            deck["slides"] += d.get("slides", [])
            seen = {t.get("term", "").lower() for t in deck.get("terms", [])}
            deck["terms"] = deck.get("terms", []) + [t for t in d.get("terms", []) if t.get("term", "").lower() not in seen]
            deck["review"] = deck.get("review", []) + d.get("review", [])
    for k in ("title", "subtitle"):
        deck[k] = re.sub(r"[,;:(\s\u2013-]*\bpart \d+ of \d+\)?", "", str(deck.get(k, "")), flags=re.I).strip(" ,;:-")
    deck["terms"] = deck.get("terms", [])[:12]
    deck["review"] = deck.get("review", [])[:8]
    return deck


def frame(video, sec, out):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", str(sec), "-i", video, "-frames:v", "1",
                    "-vf", "scale=1280:-2", "-q:v", "3", out], check=False)
    return os.path.exists(out) and os.path.getsize(out) > 0


def tb(slide, x, y, w, h, text, size, color=INK, bold=False, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP):
    box = slide.shapes.add_textbox(x, y, w, h); tf = box.text_frame; tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = Inches(0.05)
    p = tf.paragraphs[0]; p.alignment = align
    r = p.add_run(); r.text = text; f = r.font; f.size = Pt(size); f.bold = bold; f.color.rgb = color; f.name = FONT
    return tf


def bar(slide, prs, title, sub=None):
    s = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, Inches(0.95))
    s.fill.solid(); s.fill.fore_color.rgb = NAVY; s.line.fill.background()
    a = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, Inches(0.95), prs.slide_width, Inches(0.06))
    a.fill.solid(); a.fill.fore_color.rgb = TEAL; a.line.fill.background()
    tb(slide, Inches(0.5), Inches(0.12), Inches(10.6), Inches(0.75), title, 26, RGBColor(255, 255, 255), True, anchor=MSO_ANCHOR.MIDDLE)
    if sub:
        tb(slide, Inches(10.9), Inches(0.12), Inches(2.0), Inches(0.75), sub, 16, RGBColor(0xb8, 0xe6, 0xdf), True, PP_ALIGN.RIGHT, MSO_ANCHOR.MIDDLE)


def footer(slide, text, n):
    tb(slide, Inches(0.5), Inches(7.05), Inches(11), Inches(0.35), text, 9, GREY)
    tb(slide, Inches(12.2), Inches(7.05), Inches(0.7), Inches(0.35), str(n), 9, GREY, align=PP_ALIGN.RIGHT)


def bullets(tf, items, size, color=INK, first=True):
    for i, it in enumerate(items):
        p = tf.paragraphs[0] if (first and i == 0) else tf.add_paragraph()
        p.space_after = Pt(9)
        r = p.add_run(); r.text = "▪  "; r.font.color.rgb = TEAL; r.font.size = Pt(size); r.font.name = FONT
        r = p.add_run(); r.text = str(it); r.font.size = Pt(size); r.font.color.rgb = color; r.font.name = FONT


def render(deck, meta, frames, out_pptx):
    prs = Presentation(); prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    blank = prs.slide_layouts[6]
    foot = f"{meta['course']}  ·  {meta['code']}"
    n = 1
    # title
    s = prs.slides.add_slide(blank)
    bg = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, prs.slide_height); bg.fill.solid(); bg.fill.fore_color.rgb = NAVY; bg.line.fill.background()
    a = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.8), Inches(3.55), Inches(1.4), Inches(0.08)); a.fill.solid(); a.fill.fore_color.rgb = TEAL; a.line.fill.background()
    tb(s, Inches(0.8), Inches(0.8), Inches(11.5), Inches(0.5), meta["course"].upper(), 14, RGBColor(0xb8, 0xe6, 0xdf), True)
    tb(s, Inches(0.8), Inches(1.5), Inches(11.5), Inches(1.9), deck.get("title") or meta["title"], 40, RGBColor(255, 255, 255), True, anchor=MSO_ANCHOR.BOTTOM)
    tb(s, Inches(0.8), Inches(3.85), Inches(11.5), Inches(1.0), deck.get("subtitle", ""), 20, RGBColor(0xd8, 0xdd, 0xe6))
    tb(s, Inches(0.8), Inches(6.3), Inches(11.5), Inches(0.8), f"{meta['section']}\n{meta['code']}  ·  video {ts(meta['dur'])}  ·  study deck from the transcript (Strata, Qwen4)", 12, RGBColor(0xa8, 0xb0, 0xbe))
    # contents
    s = prs.slides.add_slide(blank); n += 1; bar(s, prs, "In this lesson"); footer(s, foot, n)
    box = s.shapes.add_textbox(Inches(0.7), Inches(1.35), Inches(12), Inches(5.6)); tf = box.text_frame; tf.word_wrap = True
    rows = deck["slides"]; size = 18 if len(rows) <= 10 else 14
    for i, sl in enumerate(rows):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph(); p.space_after = Pt(5)
        r = p.add_run(); r.text = f"{sl.get('time', ''):>8}   "; r.font.size = Pt(size); r.font.color.rgb = TEAL; r.font.bold = True; r.font.name = FONT
        r = p.add_run(); r.text = sl.get("title", ""); r.font.size = Pt(size); r.font.color.rgb = INK; r.font.name = FONT
    # content slides
    for i, sl in enumerate(rows):
        s = prs.slides.add_slide(blank); n += 1
        bar(s, prs, sl.get("title", ""), "▶ " + sl.get("time", "")); footer(s, foot, n)
        img = frames.get(i)
        w_txt = Inches(5.4) if img else Inches(12.2)
        box = s.shapes.add_textbox(Inches(0.55), Inches(1.35), w_txt, Inches(5.6)); tf = box.text_frame; tf.word_wrap = True
        bl = sl.get("bullets", [])[:6]
        bullets(tf, bl, 17 if img and sum(len(b) for b in bl) > 380 else 18 if img else 20)
        if img:
            pic = s.shapes.add_picture(img, Inches(6.15), Inches(1.4), width=Inches(6.7))
            pic.line.color.rgb = RGBColor(0xd0, 0xd4, 0xda)
            tb(s, Inches(6.15), pic.top + pic.height + Inches(0.05), Inches(6.7), Inches(0.3), f"video frame at {sl.get('time', '')}", 10, GREY, align=PP_ALIGN.RIGHT)
        if sl.get("notes"):
            s.notes_slide.notes_text_frame.text = sl["notes"]
    # key terms
    terms = deck.get("terms", [])
    if terms:
        s = prs.slides.add_slide(blank); n += 1; bar(s, prs, "Key terms"); footer(s, foot, n)
        half = -(-len(terms) // 2)
        for col, chunk in enumerate((terms[:half], terms[half:])):
            box = s.shapes.add_textbox(Inches(0.55 + col * 6.35), Inches(1.35), Inches(6.0), Inches(5.6)); tf = box.text_frame; tf.word_wrap = True
            for j, t in enumerate(chunk):
                p = tf.paragraphs[0] if j == 0 else tf.add_paragraph(); p.space_after = Pt(8)
                r = p.add_run(); r.text = t.get("term", "") + "  "; r.font.bold = True; r.font.size = Pt(14); r.font.color.rgb = NAVY; r.font.name = FONT
                r = p.add_run(); r.text = t.get("meaning", ""); r.font.size = Pt(13); r.font.color.rgb = INK; r.font.name = FONT
    # review: questions, then answers
    rev = deck.get("review", [])
    if rev:
        for title, key in (("Check yourself", None), ("Answers", "a")):
            s = prs.slides.add_slide(blank); n += 1; bar(s, prs, title); footer(s, foot, n)
            box = s.shapes.add_textbox(Inches(0.7), Inches(1.35), Inches(12), Inches(5.6)); tf = box.text_frame; tf.word_wrap = True
            for j, q in enumerate(rev):
                p = tf.paragraphs[0] if j == 0 else tf.add_paragraph(); p.space_after = Pt(4 if key else 12)
                r = p.add_run(); r.text = f"{j + 1}.  {q.get('q', '')}"; r.font.size = Pt(15 if key else 18); r.font.bold = bool(key); r.font.color.rgb = NAVY if key else INK; r.font.name = FONT
                if key:
                    p = tf.add_paragraph(); p.space_after = Pt(10); p.level = 1
                    r = p.add_run(); r.text = q.get("a", ""); r.font.size = Pt(13); r.font.color.rgb = INK; r.font.name = FONT
    prs.save(out_pptx)


def lessons(root):
    for d, _, fs in os.walk(root):
        for f in sorted(fs):
            if not common.is_media(f): continue
            v = os.path.join(d, f); base = os.path.splitext(v)[0]
            if os.path.exists(base + ".slides.pdf"): continue
            t = base + ".en.txt"
            if not os.path.exists(base + ".en.srt") or not os.path.exists(t) or os.path.getsize(t) == 0: continue
            yield v, base


def course_of(v):
    rel = os.path.relpath(v, common.ROOT).split(os.sep)
    return rel[0], " / ".join(rel[1:-1])


def main():
    root = os.path.abspath(sys.argv[1])
    ok = fail = 0
    for v, base in sorted(lessons(root)):
        t0 = time.time(); name = os.path.basename(base)
        course, section = course_of(v)
        code, _, title = name.partition(" ")
        try:
            dur = common.seconds(v)
            blocks = srt_blocks(base + ".en.srt")
            ctx = f"Course: {course}\nSection: {section}\nLesson file: {name}\nVideo length: {ts(dur)}"
            deck = content(ctx, blocks, dur)
            with tempfile.TemporaryDirectory(dir=common.WORK) as tmp:
                frames = {}
                for i, sl in enumerate(deck["slides"]):
                    sec = min(parse_ts(sl.get("time", "0")) + 8, max(0, dur - 2))
                    p = os.path.join(tmp, f"f{i:02d}.jpg")
                    if frame(v, sec, p): frames[i] = p
                pp = os.path.join(tmp, "deck.pptx")
                render(deck, {"course": course, "section": section, "code": code, "title": title, "dur": dur}, frames, pp)
                subprocess.run(["soffice", f"-env:UserInstallation=file://{tmp}/lo", "--headless", "--convert-to", "pdf", "--outdir", tmp, pp],
                               check=True, capture_output=True, timeout=300)
                for ext, src in ((".slides.pptx", pp), (".slides.pdf", os.path.join(tmp, "deck.pdf"))):
                    dst = base + ext
                    shutil.copyfile(src, dst + ".part"); os.chmod(dst + ".part", 0o644)
                    os.replace(dst + ".part", dst)
            ok += 1
            print(f"ok  {time.time() - t0:4.0f}s  {len(deck['slides']):2d} slides  {os.path.relpath(v, root)}", flush=True)
        except Exception as e:
            fail += 1
            print(f"FAILED: {os.path.relpath(v, root)} ({str(e)[:160]})", flush=True)
    common.finish("decks", ok, fail)


if __name__ == "__main__":
    main()
