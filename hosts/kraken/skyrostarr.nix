# ../../hosts/kraken/skyrostarr.nix
#
# Work roster (SkyRoster) -> Nextcloud calendar "SkyRostarr" (URL .../calendars/zp/roster/;
# display name; "NAV" is kept for the work Outlook calendar) (2026-12-17). At 03, 06, hourly 08-20 and 22 for everyone (today-7..+60 days)
# and at midnight (1st of the month 3 months back ..+365 days, rolling; corrections + leave far ahead):
# fetch my roster (shifts, days off, approved/pending leave and duties) and
# mirror it into the calendar - one event per
# roster day / request with a stable UID, so changes update in place and
# removals are deleted. Changes from today on -> WhatsApp after the sync
# (user 2026-12-29; ntfy only for failures, kraken's system warnings).
#
#   sudo skyrostarr-login        (re)connect: prints a link, sign in as usual,
#                               paste back the address you land on
#   sudo skyrostarr status       state of the stored session
#   sudo skyrostarr types FROM   shift + leave/duty types seen since FROM (to fill the codes)
#   sudo skyrostarr people       the team (name, short name, id) - colleagues go in the private
#                               config "people" and get their own calendar, same rules
#   sudo skyrostarr sync --person KEY --dry-run   preview one person (colour + description)
#   sudo skyrostarr google-login once: Google sign-in for the colleagues' calendars (scopes:
#                               only calendars this app creates + their sharing; token in the state dir).
#                               Sharing (2026-12-29): an e-mail switched to "share" on the settings page =
#                               the calendar is shared with it ("make changes to events", Google e-mails
#                               them); switched off = the access SkyRostarr gave is taken back. Applied
#                               after each run when a switch changed, checked nightly; hand shares untouched
#   sudo skyrostarr sync --onboard 2   first fill of the next two newly enabled colleagues (every 2 h at :20)
#   WhatsApp (user 2026-12-29): right after every hourly/nightly sync, to whoever has "whatsapp":
#                               "<number>" in the private config (me too: "me": {"whatsapp": ...}),
#                               only when their roster changed since the last message; via gowa.nix
#   sudo skyrostarr digest --whatsapp --dry-run   that message as it would go out now
#   sudo skyrostarr settings     where people + settings come from; `settings export` = JSON (agenix backup)
#   sudo skyrostarr digest --dry-run   the daily summary (skyrostarr-digest, timer off - kept for later)
#   sudo systemctl start skyrostarr-sync-full   the nightly full run, now
#   sudo skyrostarr sync --history [--dry-run]   from 2026-01-01 up to the nightly window (1st + 15th)
#   Team roster PDF (2027-01-01): a colleague whose number is switched on in the settings sends
#                               "JAN 27" to the SkyRostarr WhatsApp number and gets that month for the
#                               whole team as an A4 PDF, their own row framed. GOWA posts incoming
#                               messages to skyrostarr-wahook (127.0.0.1:8098, signed), which queues
#                               requests in /var/lib/skyrostarr-wa/spool; a path unit starts
#                               skyrostarr-grid (grid.py drain). Everyone is read from SkyRoster on
#                               demand, at most every 2 h, into /var/lib/skyrostarr/grid (never the
#                               calendars' state). Layout (teams, order, unit) in the private config "grid"
#   sudo skyrostarr-grid JAN 27 [--person KEY] [--out F.pdf] [--refresh]   the same PDF by hand
#   sudo systemctl start skyrostarr-sync ; journalctl -u skyrostarr-sync
#
# The system-specific details (login server, client, API, shift types, projection days) are in
# a private config, secrets/skyrostarr-config.age - not in this public repo.
# Who is synced and how (on/off, calendar, e-mail, WhatsApp, night view, onboarding order,
# global night view / trade mark / hidden types / colours) lives in a settings database,
# /var/lib/skyrostarr/settings/settings.db, edited in the web page skyrostarr-web
# (127.0.0.1:8099, through the tunnel behind Cloudflare Access; 2026-12-29). The first sync
# after it existed copied "me" + "people" from the private config once; since then the
# database wins (the config's copy is only a fallback). Saved changes apply from the next run.
# Night shifts per person: "night_view" in "me" / a "people" entry (or top-level for everyone) =
# "whole" (22:00-08:00 as SkyRoster has it), "split" (at midnight, the default) or
# "after-midnight" (only 00:00-08:00); display only.
# The login asks for a long-lived (offline) session, renewed by every run; if
# it's ever rejected the unit fails at once -> myServices.alerts sends
# "skyrostarr-sync failed" with "... log in again: sudo skyrostarr-login". Other
# errors get a 3 h grace (failing-since per person in the state dir) before they alert;
# an empty roster is an error, never "delete everything".
#
# The session lives in /var/lib/skyrostarr/session.json (root 0600); the
# Nextcloud side uses the app password "skyroster" (CalDAV only, revocable in
# Nextcloud > Settings > Security) from agenix.
{ config, lib, pkgs, ... }:

let
  # the folder, not the file: skyrostarr.py imports settings.py next to it (web.py too)
  src = ./skyrostarr;
  script = "${src}/skyrostarr.py";
  webPort = 8099;
  waPort = 8098;                # incoming WhatsApp messages from GOWA (gowa.nix has the same number)
  # the team roster PDF: WeasyPrint lays the page out (Chromium embedded the fonts as Type 3:
  # 4x the size, softer text); Fira Sans through its own fontconfig, or the layout shifts
  gridPython = pkgs.python3.withPackages (ps: [ ps.weasyprint ]);
  gridEnv.FONTCONFIG_FILE = "${pkgs.makeFontsConf { fontDirectories = [ pkgs.fira-sans ]; }}";
  meGoogle = "SkyRostarr-ZP";   # my roster mirrored to a Google calendar too, in the account of google-login
  env = "SKYROSTARR_STATE=/var/lib/skyrostarr SKYROSTARR_CONFIG=${config.age.secrets.skyrostarr-config.path}"
    + " SKYROSTARR_CALENDAR=roster SKYROSTARR_ME_GOOGLE=${meGoogle} NEXTCLOUD_URL=https://${config.myServices.nextcloud.hostName} NEXTCLOUD_USER=zp"
    + " NEXTCLOUD_PASSWORD_FILE=${config.age.secrets.skyroster-nextcloud.path}"   # for backfill/types by hand
    + " GOOGLE_CLIENT_FILE=${config.age.secrets.vdirsyncer-google-client.path}"    # google-login, --person dry runs
    + " GOWA_ENV_FILE=${config.age.secrets.gowa-env.path}";                       # digest by hand: WhatsApp (gowa.nix)
  cli = pkgs.writeShellScriptBin "skyrostarr" ''
    exec env ${env} ${pkgs.python3}/bin/python3 -I ${script} "$@"
  '';
  runs = {
    # grace = hours of failures before the unit fails (-> alert)
    # nobody edits rosters at night: 03, 06, hourly 08-20, 22 (16 runs) + the thorough run at midnight
    skyrostarr-sync      = { what = "daytime, everyone";             cmd = "sync";        when = "*-*-* 03,06,08..20,22:00:00"; timeout = "20min"; grace = "3"; };
    skyrostarr-sync-full = { what = "midnight, 3 months back..+1 y"; cmd = "sync --full"; when = "*-*-* 00:00:00";             timeout = "45min"; grace = "3"; };
    # 45 min nightly: a new colleague's first fill on Google (~500 events) took 19 min (2026-12-24)
    # the daily WhatsApp summary (user 2026-12-24: 20:00) - net changes since the previous one, read
    # from the state; 20:10 so the 20:00 sync has run. Timer off since 2026-12-29 (user: a message
    # after each sync instead, see above); the service stays, to start by hand
    # newly enabled colleagues: their first fill, TWO every 2 hours (user 2026-12-24: one every 6 h,
    # gentle on Google and SkyRoster; 2026-12-26: two every 2 h;
    # config "onboard_priority" = who goes first). ~5 min each (one took 19), lock held, so
    # the runs above may wait that long - hence their 20 min; nothing waiting = no requests
    skyrostarr-onboard   = { what = "first fill of new colleagues";  cmd = "sync --onboard 2"; when = "*-*-* 00/2:20:00";   timeout = "45min"; grace = "3"; };
    # months the nightly run no longer covers: 2026-01-01 up to its start, everyone, 1st and 15th
    # (user 2026-12-26: SkyRoster may back-fill Jan-Aug 2026, empty for now = a quiet no-op).
    # The first fill after a back-fill can be thousands of Google events - lock per person, 3 h;
    # fortnightly, so a failure alerts at once (grace 0) instead of waiting two weeks
    skyrostarr-history   = { what = "history before the nightly window"; cmd = "sync --history"; when = "*-*-01,15 01:30:00"; timeout = "3h"; grace = "0"; };
    skyrostarr-digest    = { what = "daily WhatsApp summary";       cmd = "digest";      when = "*-*-* 20:10:00";             timeout = "20min"; grace = "0"; timer = false; };
    # every 15 min (user 2026-12-29): our events on the colleagues' Google calendars put back as the
    # state has them, when edited or deleted by hand - from the state only (no SkyRoster requests),
    # only what changed since the last round (Google sync token); skips a round while a sync runs
    skyrostarr-repair    = { what = "put back hand edits, colleagues' Google calendars"; cmd = "repair"; when = "*:00/15:00"; timeout = "15min"; grace = "3"; };
    # WhatsApp requests for the team roster PDF (2027-01-01): started by skyrostarr-grid.path when
    # the listener queues one; reads everyone first when the last read is over 2 h old
    skyrostarr-grid      = { what = "team roster PDFs asked for by WhatsApp"; exec = "${src}/grid.py drain";
                             timeout = "20min"; grace = "0"; timer = false; env = gridEnv; python = gridPython; rw = [ "/var/lib/skyrostarr-wa" ]; };
  };
  gridCli = pkgs.writeShellScriptBin "skyrostarr-grid" ''
    exec env ${env} ${lib.concatStringsSep " " (lib.mapAttrsToList (k: v: "${k}=${v}") gridEnv)} \
      ${gridPython}/bin/python3 -I ${src}/grid.py "$@"
  '';
  login = pkgs.writeShellScriptBin "skyrostarr-login" ''
    exec env ${env} ${pkgs.python3}/bin/python3 -I ${script} login
  '';
  webService = {
    description = "SkyRostarr settings page";
    wantedBy = [ "multi-user.target" ];
    after = [ "systemd-tmpfiles-setup.service" ];
    environment = { SKYROSTARR_STATE = "/var/lib/skyrostarr"; SKYROSTARR_WEB_PORT = toString webPort; };
    serviceConfig = {
      ExecStart = "${pkgs.python3}/bin/python3 -I ${src}/web.py";
      Restart = "on-failure";
      RestartSec = 5;
      ReadOnlyPaths = [ "/var/lib/skyrostarr" ];
      ReadWritePaths = [ "/var/lib/skyrostarr/settings" ];
      InaccessiblePaths = map (f: "-/var/lib/skyrostarr/${f}") [ "session.json" "google-token.json" "gmail-token.json" ];
      IPAddressAllow = [ "localhost" ];
      IPAddressDeny = [ "any" ];
      NoNewPrivileges = true;
      PrivateTmp = true;
      PrivateDevices = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectKernelLogs = true;
      ProtectControlGroups = true;
      ProtectClock = true;
      ProtectHostname = true;
      RestrictAddressFamilies = [ "AF_INET" "AF_INET6" ];
      RestrictNamespaces = true;
      RestrictRealtime = true;
      RestrictSUIDSGID = true;
      LockPersonality = true;
      MemoryDenyWriteExecute = true;
      SystemCallArchitectures = "native";
      CapabilityBoundingSet = "";
    };
  };
  # incoming WhatsApp messages (wahook.py): checks GOWA's signature and queues "JAN 27"-style
  # requests - nothing else. Loopback only, writes only its spool, can't see SkyRostarr's state.
  wahookService = {
    description = "SkyRostarr WhatsApp requests in (from GOWA)";
    wantedBy = [ "multi-user.target" ];
    after = [ "systemd-tmpfiles-setup.service" ];
    restartTriggers = [ (builtins.hashFile "sha256" ../../secrets/skyrostarr-wahook.age) ];
    environment = { SKYROSTARR_WA_PORT = toString waPort; SKYROSTARR_WA_SPOOL = "/var/lib/skyrostarr-wa/spool"; };
    serviceConfig = {
      ExecStart = "${pkgs.python3}/bin/python3 -I ${src}/wahook.py";
      LoadCredential = [ "wahook:${config.age.secrets.skyrostarr-wahook.path}" ];
      Restart = "on-failure";
      RestartSec = 5;
      ReadWritePaths = [ "/var/lib/skyrostarr-wa" ];
      InaccessiblePaths = [ "/var/lib/skyrostarr" ];
      IPAddressAllow = [ "localhost" ];
      IPAddressDeny = [ "any" ];
      NoNewPrivileges = true;
      PrivateTmp = true;
      PrivateDevices = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectKernelLogs = true;
      ProtectControlGroups = true;
      ProtectClock = true;
      ProtectHostname = true;
      RestrictAddressFamilies = [ "AF_INET" "AF_INET6" ];
      RestrictNamespaces = true;
      RestrictRealtime = true;
      RestrictSUIDSGID = true;
      LockPersonality = true;
      MemoryDenyWriteExecute = true;
      SystemCallArchitectures = "native";
      CapabilityBoundingSet = "";
    };
  };
in
{
  age.secrets.skyroster-nextcloud.file = ../../secrets/skyroster-nextcloud.age;   # root 0400
  age.secrets.skyrostarr-config.file = ../../secrets/skyrostarr-config.age;         # root 0400
  # WHATSAPP_WEBHOOK_SECRET=<hex>: GOWA signs incoming messages with it, the listener checks (gowa.nix)
  age.secrets.skyrostarr-wahook.file = ../../secrets/skyrostarr-wahook.age;         # root 0400

  environment.systemPackages = [ cli login gridCli ];

  # the settings page (web.py): stdlib server on loopback, reached via the Cloudflare tunnel
  # (dashboard route -> http://127.0.0.1:8099, Access app in front). Root like the sync (the
  # state dir is root 0700), but it may write only the settings folder, can't see the tokens,
  # and talks to nothing but loopback - no SkyRoster or Google requests from here.
  # The service itself: webService above, merged into systemd.services below.
  systemd.tmpfiles.rules = [
    "d /var/lib/skyrostarr/settings 0700 root root -"
    "d /var/lib/skyrostarr-wa 0700 root root -"          # the listener's only writable place
    "d /var/lib/skyrostarr-wa/spool 0700 root root -"
  ];

  # renamed 2026-12-29 (skyroster-sync -> skyrostarr, clear of the employer's SkyRoster): the
  # state folder moves once - session, tokens, every person's events.json. A switch stops the
  # old units first, then runs this, then starts the new ones; same dataset, so a plain rename.
  system.activationScripts.skyrostarr-state = ''
    old=/var/lib/skyroster-sync new=/var/lib/skyrostarr
    if [ -d "$old" ] && [ ! -e "$new/session.json" ]; then
      rmdir "$new/settings" "$new" 2>/dev/null || true      # only empty leftovers (tmpfiles)
      if [ -e "$new" ]; then
        echo "skyrostarr: $new exists and isn't empty - state left in $old, move it by hand" >&2
      else
        mv "$old" "$new"
      fi
    fi
  '';

  # daytime runs (everyone): today-7 .. +60 days, WhatsApp (me, AS) on changes from today on
  # midnight (--full): 1st of the month 3 months back .. +365 days (rolling) - corrected past days, leave far ahead
  # (past changes only in the journal).
  # Each run only touches its own window; a lock keeps them from overlapping.
  systemd.services = lib.mapAttrs (name: v: {
    description = "SkyRostarr (${v.what})";
    # a rebuild must not kill a running sync (2026-12-26: two quick rebuilds stopped an onboarding
    # fill halfway -> failure alert); it finishes on the old version, the next run uses the new one
    restartIfChanged = false;
    stopIfChanged = false;
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    environment = {
      SKYROSTARR_STATE = "/var/lib/skyrostarr";
      SKYROSTARR_CALENDAR = "roster";
      SKYROSTARR_ME_GOOGLE = meGoogle;
      NEXTCLOUD_URL = "https://${config.myServices.nextcloud.hostName}";
      NEXTCLOUD_USER = "zp";
      NTFY_SERVER = lib.optionalString config.myServices.alerts.enable config.myServices.alerts.server;
      SKYROSTARR_GRACE_HOURS = v.grace;
    } // (v.env or { });
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${v.python or pkgs.python3}/bin/python3 -I ${v.exec or "${script} ${v.cmd}"}";
      ReadWritePaths = v.rw or [ ];
      StateDirectory = "skyrostarr";
      StateDirectoryMode = "0700";
      LoadCredential = [
        "config:${config.age.secrets.skyrostarr-config.path}"
        "nextcloud:${config.age.secrets.skyroster-nextcloud.path}"
        # colleagues' Google calendars: the family sync's OAuth client (family-calendar-sync.nix)
        "google-client:${config.age.secrets.vdirsyncer-google-client.path}"
        # the daily summary by WhatsApp: GOWA's basic auth (gowa.nix), to its loopback API
        "gowa:${config.age.secrets.gowa-env.path}"
      ] ++ lib.optional config.myServices.alerts.enable "ntfy-topic:${config.age.secrets.ntfy-topic.path}";
      TimeoutStartSec = v.timeout;
      NoNewPrivileges = true;
      PrivateTmp = true;
      PrivateDevices = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" ];
      RestrictNamespaces = true;
      LockPersonality = true;
      CapabilityBoundingSet = "";
    };
  }) runs // { skyrostarr-web = webService; skyrostarr-wahook = wahookService; };

  # a request queued by the listener starts the PDF run (it takes every file out, so this
  # fires again only for a new request)
  systemd.paths.skyrostarr-grid = {
    wantedBy = [ "paths.target" ];
    pathConfig = { PathExistsGlob = "/var/lib/skyrostarr-wa/spool/*.json"; Unit = "skyrostarr-grid.service"; };
  };

  systemd.timers = lib.mapAttrs (name: v: {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = v.when; RandomizedDelaySec = "5min"; Persistent = true; };
  }) (lib.filterAttrs (_: v: v.timer or true) runs);   # timer = false: the service only, by hand

  myServices.alerts.failureUnits = lib.mkIf config.myServices.alerts.enable (lib.attrNames runs ++ [ "skyrostarr-web" "skyrostarr-wahook" ]);
}
