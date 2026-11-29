"""karma's two User Scripts, ported to kraken (systemd timers, arr-scripts.nix).

backlog: ONE missing-item search per run, alternating Radarr / Sonarr, so
         a minutely timer gives each app ~30 searches an hour as a steady
         drip instead of a burst.
fix-year: Sonarr sometimes creates a new series folder before its metadata
          refresh filled in the year -> "Title ()" forever. Series with no
          files yet are PUT back with the right path (moveFiles=true);
          series that already have files are only reported (ntfy, once).

API only - no media folders are read, so the HDDs can stay asleep. The API
keys come from each app's own config.xml, so rotating a key needs nothing
here. State (turn + offsets, flagged list) lives in $STATE_DIRECTORY.
"""
import json
import os
import re
import subprocess
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

APPDATA = "/srv/appdata/karma"
HOST = "192.168.15.1"   # the VPN namespace's address, where the arrs listen
APPS = {"sonarr": 8989, "radarr": 7878}
STATE = os.environ.get("STATE_DIRECTORY", "/var/lib/arr-scripts")
NTFY = "/run/current-system/sw/bin/ntfy-send"


class Api:
    def __init__(self, app):
        root = ET.parse(f"{APPDATA}/{app}/config.xml").getroot()
        self.key = root.findtext("ApiKey")
        self.base = f"http://{HOST}:{APPS[app]}/api/v3"

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"X-Api-Key": self.key, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or "null")


def read(name, default):
    try:
        with open(os.path.join(STATE, name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write(name, value):
    with open(os.path.join(STATE, name), "w") as f:
        json.dump(value, f)


def next_item(missing, name):
    if not missing:
        return None
    missing = sorted(missing)
    offset = int(read(name, 0)) % len(missing)
    write(name, (offset + 1) % len(missing))
    return missing[offset]


def aired(ep, now):
    d = ep.get("airDateUtc")
    return d is not None and datetime.fromisoformat(d.replace("Z", "+00:00")) <= now


def backlog():
    turn = int(read("turn.json", 0))
    write("turn.json", 1 - turn)
    if turn == 0:
        api = Api("radarr")
        missing = [m["id"] for m in api.call("GET", "/movie")
                   if m["monitored"] and not m["hasFile"] and m.get("isAvailable", True)]
        item = next_item(missing, "radarr_offset.json")
        if item:
            print(f"Radarr: searching movie id {item} ({len(missing)} missing)")
            api.call("POST", "/command", {"name": "MoviesSearch", "movieIds": [item]})
        else:
            print("Radarr: nothing missing")
    else:
        api = Api("sonarr")
        now = datetime.now(timezone.utc)
        missing = []
        for s in api.call("GET", "/series"):
            missing += [e["id"] for e in api.call("GET", f"/episode?seriesId={s['id']}")
                        if e["monitored"] and not e["hasFile"]
                        and e["seasonNumber"] != 0 and aired(e, now)]
        item = next_item(missing, "sonarr_offset.json")
        if item:
            print(f"Sonarr: searching episode id {item} ({len(missing)} missing)")
            api.call("POST", "/command", {"name": "EpisodeSearch", "episodeIds": [item]})
        else:
            print("Sonarr: nothing missing")


def notify(title, msg):
    try:
        subprocess.run([NTFY, title, "default", "file_folder"], input=msg.encode(),
                       timeout=30, check=False)
    except OSError as e:
        print(f"ntfy failed: {e}")


def fix_year():
    api = Api("sonarr")
    flagged = read("flagged.json", {})
    still = {}
    broken = [s for s in api.call("GET", "/series") if re.search(r"\(\)$", s["path"])]
    if not broken:
        print("No empty-year folders found.")
    for s in broken:
        sid = str(s["id"])
        try:
            if not s.get("year"):
                print(f"SKIP: {s['title']} - year not in Sonarr's DB yet, retrying next run")
                still[sid] = s["path"]
                continue
            new_path = re.sub(r"\(\)$", f"({s['year']})", s["path"])
            files = api.call("GET", f"/episodefile?seriesId={s['id']}")
            if not files:
                s["path"] = new_path
                api.call("PUT", f"/series/{s['id']}?moveFiles=true", s)
                print(f"FIXED: [{s['title']}] -> {new_path}")
            else:
                if sid not in flagged:
                    msg = (f"{s['title']}: {len(files)} file(s) already in {s['path']}, "
                           f"should be {new_path} - fix by hand (Sonarr -> Edit -> path)")
                    print(f"FLAGGED: {msg}")
                    notify("Sonarr \"()\" folder", msg)
                still[sid] = new_path
        except Exception as e:  # keep going with the other series
            print(f"ERROR [{s.get('title')}]: {e}")
            still[sid] = s["path"]
    write("flagged.json", still)


if __name__ == "__main__":
    {"backlog": backlog, "fix-year": fix_year}[sys.argv[1]]()
