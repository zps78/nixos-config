# ../../hosts/kraken/skyroster-sync.nix
#
# Work roster (SkyRoster) -> Nextcloud calendar "SkyRoster" (URL .../calendars/zp/roster/;
# display name; "NAV" is kept for the work Outlook calendar) (2026-12-17). Hourly for me, every 3 h for the colleagues (today-7..+60 days)
# and nightly at 02:00 (1st of the month 3 months back ..+120 days, rolling; corrections to recent months):
# fetch my roster (shifts, days off, approved/pending leave and duties) and
# mirror it into the calendar - one event per
# roster day / request with a stable UID, so changes update in place and
# removals are deleted. A change from today on -> ntfy
# ("Fri 25 Dec: M08 -> T14").
#
#   sudo skyroster-login        (re)connect: prints a link, sign in as usual,
#                               paste back the address you land on
#   sudo skyroster status       state of the stored session
#   sudo skyroster types FROM   shift + leave/duty types seen since FROM (to fill the codes)
#   sudo skyroster people       the team (name, short name, id) - colleagues go in the private
#                               config "people" and get their own calendar, same rules
#   sudo skyroster sync --person KEY --dry-run   preview one person (colour + description)
#   sudo skyroster google-login once: Google sign-in for the colleagues' calendars (scope:
#                               only calendars this app creates; token in the state dir)
#   sudo systemctl start skyroster-sync-full   the nightly full run, now
#   sudo systemctl start skyroster-sync ; journalctl -u skyroster-sync
#
# The system-specific details (login server, client, API, shift types) are in
# a private config, secrets/skyroster-config.age - not in this public repo.
# The login asks for a long-lived (offline) session, renewed by every run; if
# it's ever rejected the unit fails at once -> myServices.alerts sends
# "skyroster-sync failed" with "... log in again: sudo skyroster-login". Other
# errors get a grace (3 h for my hourly run, 5 h for the colleagues' 3-hourly one; failing-since in the state dir) before they alert;
# an empty roster is an error, never "delete everything".
#
# The session lives in /var/lib/skyroster-sync/session.json (root 0600); the
# Nextcloud side uses the app password "skyroster" (CalDAV only, revocable in
# Nextcloud > Settings > Security) from agenix.
{ config, lib, pkgs, ... }:

let
  script = ./skyroster-sync/skyroster.py;
  env = "SKYROSTER_STATE=/var/lib/skyroster-sync SKYROSTER_CONFIG=${config.age.secrets.skyroster-config.path}"
    + " SKYROSTER_CALENDAR=roster NEXTCLOUD_URL=https://${config.myServices.nextcloud.hostName} NEXTCLOUD_USER=zp"
    + " NEXTCLOUD_PASSWORD_FILE=${config.age.secrets.skyroster-nextcloud.path}"   # for backfill/types by hand
    + " GOOGLE_CLIENT_FILE=${config.age.secrets.vdirsyncer-google-client.path}";   # google-login, --person dry runs
  cli = pkgs.writeShellScriptBin "skyroster" ''
    exec env ${env} ${pkgs.python3}/bin/python3 -I ${script} "$@"
  '';
  runs = {
    # grace = hours of failures before the unit fails (-> alert): ~3 runs for the frequent ones
    skyroster-sync      = { what = "hourly, me";             args = " --person me";  when = "hourly";           timeout = "5min";  grace = "3"; };
    skyroster-sync-team = { what = "every 3 h, colleagues";  args = " --colleagues"; when = "*-*-* 00/3:00:00"; timeout = "10min"; grace = "5"; };
    skyroster-sync-full = { what = "nightly, 3 months back"; args = " --full";       when = "*-*-* 02:00:00";   timeout = "20min"; grace = "3"; };
  };
  login = pkgs.writeShellScriptBin "skyroster-login" ''
    exec env ${env} ${pkgs.python3}/bin/python3 -I ${script} login
  '';
in
{
  age.secrets.skyroster-nextcloud.file = ../../secrets/skyroster-nextcloud.age;   # root 0400
  age.secrets.skyroster-config.file = ../../secrets/skyroster-config.age;         # root 0400

  environment.systemPackages = [ cli login ];

  # hourly (me) / every 3 h at 00, 03, 06 ... (colleagues): today-7 .. +60 days, alerts (mine) on changes from today on
  # nightly 02:00 (--full): 1st of the month 3 months back .. +120 days (rolling) - corrected past days
  # as one quiet summary ("Past roster updated"), far-future changes as a silent alert.
  # Each run only touches its own window; a lock keeps them from overlapping.
  systemd.services = lib.mapAttrs (name: v: {
    description = "Work roster -> calendar sync (${v.what})";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    environment = {
      SKYROSTER_STATE = "/var/lib/skyroster-sync";
      SKYROSTER_CALENDAR = "roster";
      NEXTCLOUD_URL = "https://${config.myServices.nextcloud.hostName}";
      NEXTCLOUD_USER = "zp";
      NTFY_SERVER = lib.optionalString config.myServices.alerts.enable config.myServices.alerts.server;
      SKYROSTER_GRACE_HOURS = v.grace;
    };
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${pkgs.python3}/bin/python3 -I ${script} sync${v.args}";
      StateDirectory = "skyroster-sync";
      StateDirectoryMode = "0700";
      LoadCredential = [
        "config:${config.age.secrets.skyroster-config.path}"
        "nextcloud:${config.age.secrets.skyroster-nextcloud.path}"
        # colleagues' Google calendars: the family sync's OAuth client (family-calendar-sync.nix)
        "google-client:${config.age.secrets.vdirsyncer-google-client.path}"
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
  }) runs;

  systemd.timers = lib.mapAttrs (name: v: {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = v.when; RandomizedDelaySec = "5min"; Persistent = true; };
  }) runs;

  myServices.alerts.failureUnits = lib.mkIf config.myServices.alerts.enable (lib.attrNames runs);
}
