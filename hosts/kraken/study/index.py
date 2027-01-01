#!/usr/bin/env python3
"""index.py <course dir>: study index, "00 Study Index.md" + ".pdf" in the course folder, built from the
per-video .summary.md files. Module/course overviews come from Strata (cached in
$STUDY_WORK/overviews.json, so reruns only ask for new modules).

Rerun after the decks are made: lessons then link their .slides.pdf."""
import collections, glob, json, os, re, sys, urllib.parse
import common
import markdown
from weasyprint import HTML

CACHE = os.path.join(common.WORK, "overviews.json")
NAME = "00 Study Index"

OV_SYS = """You write study guides for a professional futures day-trading course (order flow, price ladder / DOM, footprint, tape reading, volume profile; futures such as ES, NQ, crude, gold, Bund, Bobl, Euro Stoxx, Treasuries, FX). You get the per-lesson summaries of one module (or the module overviews of a whole course).
Answer in English, plain prose, no headings, no lists, no preamble:
3-5 sentences: what this part teaches as a whole, how the lessons build on each other, and what the student should be able to do afterwards (what to practise)."""


def ask(prompt):
    """An overview, or "" - which is not cached, so the next run asks again."""
    try:
        return common.ask(OV_SYS, prompt, 4000, timeout=900)
    except (RuntimeError, common.StrataDown) as e:
        print(f"  no overview: {e}", flush=True)
        return ""


def parse_summary(p):
    s = open(p, errors="ignore").read()
    d = {"title": "", "summary": "", "points": [], "terms": []}
    m = re.search(r"^# (.+)$", s, re.M); d["title"] = m.group(1).strip() if m else ""
    m = re.search(r"^SUMMARY:\s*(.+?)(?=\n\s*\n|\nKEY POINTS:|\Z)", s, re.M | re.S); d["summary"] = " ".join(m.group(1).split()) if m else ""
    m = re.search(r"^KEY POINTS:\s*\n(.*?)(?=\n\s*KEY TERMS:|\Z)", s, re.M | re.S)
    if m: d["points"] = [l.strip()[2:].strip() for l in m.group(1).splitlines() if l.strip().startswith("- ")]
    m = re.search(r"^KEY TERMS:\s*(.+)$", s, re.M)
    if m: d["terms"] = [t.strip() for t in m.group(1).split(",") if t.strip()]
    return d


def dur(v):
    x = int(common.seconds(v))
    if not x: return ""
    return f"{x // 3600}:{x % 3600 // 60:02d}:{x % 60:02d}" if x >= 3600 else f"{x // 60}:{x % 60:02d}"


def link(rel, label):
    return f"[{label}]({urllib.parse.quote(rel)})"


def natural(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def build(course, cache):
    root = os.path.join(common.ROOT, course)
    groups = collections.OrderedDict()   # folder rel -> [lesson]
    docs = collections.defaultdict(list)
    for d, dirs, fs in sorted(os.walk(root), key=lambda x: natural(x[0])):
        dirs.sort(key=natural)
        rel = os.path.relpath(d, root)
        for f in sorted(fs, key=natural):
            p = os.path.join(rel, f) if rel != "." else f
            if f.startswith(NAME): continue
            if common.is_media(f):
                base = os.path.splitext(p)[0]; full = os.path.join(root, base)
                sm = full + ".summary.md"; txt = full + ".en.txt"
                silent = os.path.exists(txt) and os.path.getsize(txt) == 0
                les = {"file": p, "base": base, "name": os.path.basename(base), "dur": dur(os.path.join(root, p)),
                       "silent": silent, "s": parse_summary(sm) if os.path.exists(sm) else None,
                       "deck": base + ".slides.pdf" if os.path.exists(full + ".slides.pdf") else None,
                       "srt": base + ".en.srt" if os.path.exists(full + ".en.srt") else None,
                       "txt": base + ".en.txt" if os.path.exists(txt) and not silent else None}
                groups.setdefault(rel, []).append(les)
            elif f.lower().endswith((".pdf", ".docx", ".xlsx", ".png")) and ".slides." not in f:
                docs[rel].append(p)
    # overviews
    for g, ls in groups.items():
        sums = [f"{l['name']}: {l['s']['summary']}" for l in ls if l["s"]]
        key = f"{course}|{g}"
        if sums and not cache.get(key):
            print(f"  overview: {g}", flush=True)
            cache[key] = ask(f"Course: {course}\nModule folder: {g}\n\nLesson summaries:\n" + "\n".join(sums))
    ck = f"{course}|COURSE"
    if not cache.get(ck):
        mods = [f"{g}: {cache.get(f'{course}|{g}', '')}" for g in groups if cache.get(f"{course}|{g}")]
        if mods:
            print("  overview: course", flush=True)
            cache[ck] = ask(f"Course: {course}\n\nModule overviews:\n" + "\n".join(mods))
    # markdown
    nv = sum(len(v) for v in groups.values()); ns = sum(1 for v in groups.values() for l in v if l["silent"])
    nd = sum(1 for v in groups.values() for l in v if l["deck"])
    out = [f"# {course}", "", f"_Study index: {nv} videos ({nv - ns} with speech, {ns} silent replays/clips), "
           f"{nd} study decks. Summaries, key points and terms by Strata (Qwen4) from the Whisper transcripts; "
           f"links are relative to this folder._", ""]
    if cache.get(ck): out += ["## Course overview", "", cache[ck], ""]
    out += ["## Contents", ""]
    for g in groups:
        title = "Course root" if g == "." else g.replace(os.sep, " / ")
        out.append(f"- [{title}](#{re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')})")
    out.append("")
    terms = collections.defaultdict(list)
    for g, ls in groups.items():
        title = "Course root" if g == "." else g.replace(os.sep, " / ")
        out += [f"## {title}", ""]
        if cache.get(f"{course}|{g}"): out += [cache[f"{course}|{g}"], ""]
        if docs.get(g):
            out += ["Documents: " + " · ".join(link(p, os.path.basename(p)) for p in docs[g]), ""]
        for l in ls:
            code, _, rest = l["name"].partition(" ")
            head = l["s"]["title"] if l["s"] and l["s"]["title"] else rest
            out.append(f"### {code} {head}")
            out.append("")
            meta = [f"{l['dur']}" if l["dur"] else "", link(l["file"], "video")]
            if l["deck"]: meta.append(link(l["deck"], "study deck"))
            if l["txt"]: meta.append(link(l["txt"], "transcript"))
            out.append(f"_{rest}_  ·  " + "  ·  ".join(m for m in meta if m))
            out.append("")
            if l["silent"]:
                hint = ""
                if ".D1A " in l["name"]:
                    hint = " Practise on it first, then watch the guided Drill 1B of the same session."
                out += [f"Silent video (no commentary).{hint}", ""]
                continue
            if l["s"]:
                out += [l["s"]["summary"], ""]
                out += [f"- {p}" for p in l["s"]["points"]] + [""]
                for t in l["s"]["terms"]:
                    terms[t.lower()].append((t, code))
    # term index: terms in 2+ lessons
    ti = sorted(((v[0][0], sorted({c for _, c in v}, key=natural)) for k, v in terms.items() if len({c for _, c in v}) >= 2),
                key=lambda x: x[0].lower())
    if ti:
        out += ["## Term index", "", "_Terms that come up in two or more lessons, with the lesson codes._", ""]
        out += [f"- **{t}**: {', '.join(cs)}" for t, cs in ti] + [""]
    missing = sum(1 for g, ls in groups.items() if any(l["s"] for l in ls) and not cache.get(f"{course}|{g}"))
    # every other stage skips a video without an English transcript, so say so here
    for l in (l for ls in groups.values() for l in ls):
        full = os.path.join(root, l["base"])
        if not (os.path.exists(full + ".en.txt") and os.path.exists(full + ".en.srt")):
            other = [os.path.basename(s) for s in glob.glob(glob.escape(full) + ".[a-z][a-z].srt")]
            print(f"NO ENGLISH TRANSCRIPT: {l['file']}" + (f" (only {', '.join(other)})" if other else ""), flush=True)
            missing += 1
    return "\n".join(out), missing


CSS = """
@page { size: A4; margin: 18mm 16mm 18mm 16mm; @bottom-right { content: counter(page); font-size: 8pt; color: #6b7280; } }
body { font-family: 'DejaVu Sans', sans-serif; font-size: 9.5pt; line-height: 1.45; color: #22262e; }
h1 { font-size: 20pt; color: #14223a; border-bottom: 3px solid #1f9e8f; padding-bottom: 4pt; }
h2 { font-size: 14pt; color: #14223a; margin-top: 18pt; border-bottom: 1px solid #d0d4da; padding-bottom: 2pt; page-break-after: avoid; }
h3 { font-size: 10.5pt; color: #14223a; margin: 12pt 0 2pt; page-break-after: avoid; }
h3 + p { margin-top: 0; color: #6b7280; font-size: 8.5pt; }
a { color: #1f7f74; text-decoration: none; }
ul { margin: 2pt 0 6pt; padding-left: 14pt; } li { margin: 1pt 0; }
em { color: #6b7280; }
"""


def main():
    course = os.path.relpath(os.path.abspath(sys.argv[1]), common.ROOT)
    cache = json.load(open(CACHE)) if os.path.exists(CACHE) else {}
    md, missing = build(course, cache)
    common.write(CACHE, json.dumps(cache, indent=1))
    root = os.path.join(common.ROOT, course)
    body = markdown.markdown(md, extensions=["toc", "sane_lists"])
    pdf = os.path.join(root, NAME + ".pdf")
    HTML(string=f"<html><head><meta charset='utf-8'><style>{CSS}</style></head><body>{body}</body></html>", base_url=root + "/").write_pdf(pdf + ".part")
    os.replace(pdf + ".part", pdf)
    common.write(os.path.join(root, NAME + ".md"), md)
    print(f"  -> {NAME}.md + .pdf ({len(md.split())} words)", flush=True)
    common.finish("index", 1, missing)


if __name__ == "__main__":
    main()
