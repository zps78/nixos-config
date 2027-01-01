#!/usr/bin/env python3
"""translate.py <course dir>: translate non-English Whisper subtitles to English with Strata, keeping the timings:
<base>.<lang>.srt -> <base>.en.srt + <base>.en.txt (the original stays).

Skips videos that already have .en.srt + .en.txt."""
import json, os, re, sys, time
import common

LANGS = {"fr": "French", "de": "German", "es": "Spanish", "it": "Italian", "pt": "Portuguese", "nl": "Dutch"}
SYS = """You translate subtitles of a futures day-trading video (order flow, DOM / order book, Bookmap, footprint, volume profile, market profile; DAX, Euro Stoxx, Bund, ES, YM, EUR/USD) from {lang} into natural, fluent English.
Keep the trading jargon in its usual English form (e.g. "carnet d'ordres" = order book, "acheteurs/vendeurs" = buyers/sellers, "zone de valeur" = value area, "déséquilibre" = imbalance, "mèche" = wick).
Translate slang and informal speech by meaning, not word for word. Keep numbers and prices exactly.
You get a JSON object of numbered subtitle lines; consecutive lines may split one sentence - translate so each line still reads naturally, but keep every key and put each line's meaning under its own key.
Reply with the JSON object only: the same keys, English text as values."""


def ask(lang, chunk):
    def same_keys(text):
        d = common.parse_json(text)
        if set(d) != set(chunk) or not all(isinstance(v, str) for v in d.values()):
            raise ValueError(f"keys {len(set(d) & set(chunk))}/{len(chunk)}")
        return d
    return common.ask(SYS.format(lang=lang), json.dumps(chunk, ensure_ascii=False), 8000, same_keys, temperature=0.2, timeout=900, tries=3)


def tr(lang, chunk):
    """ask(); if a chunk keeps coming back incomplete, split it in halves (down to one line,
    which then stays in the original language rather than failing the whole video).
    An unreachable Strata (StrataDown) does fail it, so a rerun translates it properly."""
    try:
        return ask(lang, chunk)
    except RuntimeError:
        if len(chunk) == 1:
            return dict(chunk)
        ks = list(chunk); h = len(ks) // 2
        return {**tr(lang, {k: chunk[k] for k in ks[:h]}), **tr(lang, {k: chunk[k] for k in ks[h:]})}


def main():
    root = os.path.abspath(sys.argv[1]); ok = fail = 0
    for d, _, fs in sorted(os.walk(root)):
        for f in sorted(fs):
            m = re.match(r"^(.*)\.([a-z]{2})\.srt$", f)
            if not m or m.group(2) == "en" or m.group(2) not in LANGS: continue
            base = os.path.join(d, m.group(1)); src = os.path.join(d, f)
            if os.path.exists(base + ".en.srt") and os.path.exists(base + ".en.txt"): continue
            t0 = time.time()
            try:
                raw = open(src, encoding="utf-8", errors="ignore").read().strip()
                cues = re.findall(r"(\d+)\s*\n(\d\d:\d\d:\d\d[,.]\d+ --> \d\d:\d\d:\d\d[,.]\d+)\s*\n(.*?)(?=\n\s*\n\d+\s*\n|\Z)", raw, re.S)
                if not cues:
                    out_srt, out_txt = "", ""
                else:
                    texts = {str(i): " ".join(t.split()) for i, (_, _, t) in enumerate(cues)}
                    en = {}
                    keys = list(texts)
                    for i in range(0, len(keys), 40):
                        en.update(tr(LANGS[m.group(2)], {k: texts[k] for k in keys[i:i + 40]}))
                    out_srt = "\n\n".join(f"{n + 1}\n{tc}\n{en[str(n)].strip()}" for n, (_, tc, _) in enumerate(cues)) + "\n"
                    out_txt = "\n".join(en[str(n)].strip() for n in range(len(cues))) + "\n"
                for ext, txt in ((".en.srt", out_srt), (".en.txt", out_txt)):
                    p = base + ext
                    common.write(p, txt)
                ok += 1
                print(f"ok  {time.time() - t0:4.0f}s  {len(cues):5d} cues  {os.path.relpath(src, root)}", flush=True)
            except Exception as e:
                fail += 1
                print(f"FAILED: {os.path.relpath(src, root)} ({str(e)[:150]})", flush=True)
    common.finish("translated", ok, fail)


if __name__ == "__main__":
    main()
