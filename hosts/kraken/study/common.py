"""Shared by the study-course stages: the Strata client, media helpers, safe writes.
Settings come from the environment (hosts/kraken/study.nix); the API key is never printed."""
import json, os, re, subprocess, sys, time, urllib.request

URL = os.environ.get("STRATA_URL", "http://127.0.0.1:8091") + "/v1/chat/completions"
KEY = os.environ.get("STRATA_API_KEY", "")
ROOT = os.environ.get("STUDY_ROOT", "/srv/trading")
WORK = os.environ.get("STUDY_WORK", "/mnt/scratch/study")
# same list as whisper-batch (hosts/kraken/whisper.nix), any case
MEDIA = (".mp4", ".mkv", ".mov", ".avi", ".m4v", ".webm", ".wmv", ".mp3", ".m4a", ".flv")
COURSE = ("a professional futures day-trading course (order flow, price ladder / DOM, footprint, tape reading, volume profile; "
          "futures such as ES, NQ, crude, gold, Bund, Bobl, Euro Stoxx, Treasuries, FX)")

if not KEY: sys.exit("no STRATA_API_KEY - start it through study-course")


def is_media(f):
    return f.lower().endswith(MEDIA)


class StrataDown(Exception):
    """No answer at all (not loaded, stopped) - as opposed to an unusable one (RuntimeError)."""


def ask(system, user, max_tokens, parse=lambda c: c, temperature=0.3, timeout=1500, tries=4):
    """One chat request. parse() turns the answer into the result and raises if it is unusable;
    retried with a pause (Strata answers 502 while it loads), with more room if it was cut off."""
    body = {"model": "qwen4", "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max_tokens, "temperature": temperature, "reasoning_effort": "low"}
    last, down = "?", False
    for attempt in range(tries):
        try:
            req = urllib.request.Request(URL, json.dumps(body).encode(), {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                ch = json.load(r)["choices"][0]
        except Exception as e:
            last, down = f"{type(e).__name__}: {e}"[:120], True
            if attempt < tries - 1: time.sleep(10 * (attempt + 1))
            continue
        last, down = ch.get("finish_reason"), False
        if last == "length":
            body["max_tokens"] = min(body["max_tokens"] + max_tokens, 3 * max_tokens); continue
        text = (ch["message"].get("content") or "").strip()
        if last != "stop" or not text: continue
        try:
            return parse(text)
        except Exception as e:
            last = f"unusable answer: {e}"[:120]
    raise (StrataDown if down else RuntimeError)(f"Strata failed ({last})")


def parse_json(text):
    return json.loads(text[text.find("{"): text.rfind("}") + 1])


def seconds(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path], capture_output=True, text=True)
    try: return float(r.stdout.strip())
    except ValueError: return 0.0


def write(path, text):
    """Complete or not at all: a stage treats an existing file as done."""
    with open(path + ".part", "w", encoding="utf-8") as o: o.write(text)
    os.replace(path + ".part", path)


def finish(what, ok, fail):
    print(f"done: {ok} {what}, {fail} failed", flush=True)
    sys.exit(1 if fail else 0)
