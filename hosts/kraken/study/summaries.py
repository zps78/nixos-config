#!/usr/bin/env python3
"""summaries.py <course dir>: <video>.summary.md from <video>.en.txt with Strata.
Transcripts over LONG words are summarised in ~8k-word parts, then combined.
Skips videos without speech and those already summarised."""
import os, re, sys, time
from common import COURSE, WORK, ask, finish, is_media, seconds, write

LONG = 18000
FMT = """Answer in English, exactly in this format and nothing else:
TITLE: <a precise lesson title, at most 8 words, no numbering>
SUMMARY: <2-3 sentences: what the lesson teaches>
KEY POINTS:
- <4 to 6 concrete points a trader should remember>
KEY TERMS: <comma-separated jargon and instruments mentioned>"""
SYS = f"""You summarise one video lesson of {COURSE}. The text is an automatic transcript and may misspell jargon (e.g. "Bun" means "Bund"). {FMT}"""
PART_SYS = f"""You take study notes on one part of a long recording (webinar / coaching day / lesson) from {COURSE}.
The text is an automatic transcript and may misspell jargon. Write dense notes: the topics covered in order, concrete rules,
setups, numbers, examples and trades discussed, and the jargon used. Plain text, at most 350 words, no preamble."""
FINAL_SYS = f"""You summarise one long recording from {COURSE}. You get the study notes of its consecutive parts. {FMT}"""


def checked(res):
    if not (re.search(r"^TITLE:", res, re.M) and re.search(r"^KEY POINTS:", res, re.M)):
        raise ValueError("not in the asked format")
    return res


def summarise(course, rel, text):
    words = text.split()
    if len(words) < LONG:
        return ask(SYS, f"Course: {course}\nSection and file name: {rel}\n\nTranscript:\n{text}", 6000, checked), 1
    n = -(-len(words) // 8000); per = -(-len(words) // n)
    notes = []
    for i in range(n):
        part = " ".join(words[i * per:(i + 1) * per])
        notes.append(f"Part {i + 1}/{n}:\n" + ask(PART_SYS, f"Course: {course}\nRecording: {rel}\nPart {i + 1} of {n}.\n\nTranscript:\n{part}", 3000))
    return ask(FINAL_SYS, f"Course: {course}\nRecording: {rel}\n\n" + "\n\n".join(notes), 6000, checked), n


def main():
    root = os.path.abspath(sys.argv[1]); course = os.path.basename(root); ok = fail = 0
    for d, _, fs in sorted(os.walk(root)):
        for f in sorted(fs):
            if not is_media(f): continue
            base = os.path.splitext(os.path.join(d, f))[0]; txt = base + ".en.txt"; out = base + ".summary.md"
            if os.path.exists(out) or not os.path.exists(txt) or os.path.getsize(txt) == 0: continue
            rel = os.path.relpath(base, root); t0 = time.time()
            try:
                res, n = summarise(course, rel, open(txt, encoding="utf-8", errors="ignore").read())
                title = re.search(r"^TITLE:\s*(.+)$", res, re.M).group(1).strip()
                dur = int(seconds(os.path.join(d, f)))
                body = "\n".join(l for l in res.splitlines() if not l.startswith("TITLE:"))
                parts = f", in {n} parts" if n > 1 else ""
                write(out, f"# {title}\n\n_Source: {rel} ({dur or '?'} s) - summary by Strata (Qwen4) from the Whisper transcript{parts}_\n\n{body}\n")
                with open(os.path.join(WORK, "titles.tsv"), "a", encoding="utf-8") as o: o.write(f"{rel}\t{title}\n")
                ok += 1; print(f"ok  {time.time() - t0:4.0f}s{parts}: {rel} -> {title}", flush=True)
            except Exception as e:
                fail += 1; print(f"FAILED: {rel} ({str(e)[:160]})", flush=True)
    finish("summarised", ok, fail)


if __name__ == "__main__":
    main()
