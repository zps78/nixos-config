# ../../hosts/kraken/skyroster-sync.nix
#
# Work roster (SkyRoster) -> Nextcloud calendar "NAV" (URL .../calendars/zp/roster/;
# display name renamed 2026-12-17) (2026-12-17). Hourly:
# fetch my roster (shifts, days off, approved/pending leave and duties, 7 days
# back to 120 days ahead) and mirror it into the calendar - one event per
# roster day / request with a stable UID, so changes update in place and
# removals are deleted. A change from today on -> ntfy
# ("Fri 25 Dec: M08 08:00-14:00 -> T14 14:00-22:00").
#
#   sudo skyroster-login        (re)connect: prints a link, sign in as usual,
#                               paste back the address you land on
#   sudo skyroster status       state of the stored session
#   sudo skyroster types FROM   shift + leave/duty types seen since FROM (to fill the codes)
#   sudo skyroster backfill FROM  one-off: FROM..yesterday into the calendar (kept by the sync)
#   sudo systemctl start skyroster-sync ; journalctl -u skyroster-sync
#
# The system-specific details (login server, client, API, shift types) are in
# a private config, secrets/skyroster-config.age - not in this public repo.
# The login asks for a long-lived (offline) session, renewed by every run; if
# it's ever rejected the unit fails at once -> myServices.alerts sends
# "skyroster-sync failed" with "... log in again: sudo skyroster-login". Other
# errors get a 3 h grace (failing-since in the state dir) before they alert;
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
    + " NEXTCLOUD_PASSWORD_FILE=${config.age.secrets.skyroster-nextcloud.path}";   # for backfill/types by hand
  cli = pkgs.writeShellScriptBin "skyroster" ''
    exec env ${env} ${pkgs.python3}/bin/python3 -I ${script} "$@"
  '';
  login = pkgs.writeShellScriptBin "skyroster-login" ''
    exec env ${env} ${pkgs.python3}/bin/python3 -I ${script} login
  '';
in
{
  age.secrets.skyroster-nextcloud.file = ../../secrets/skyroster-nextcloud.age;   # root 0400
  age.secrets.skyroster-config.file = ../../secrets/skyroster-config.age;         # root 0400

  environment.systemPackages = [ cli login ];

  systemd.services.skyroster-sync = {
    description = "Work roster -> Nextcloud calendar sync";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    environment = {
      SKYROSTER_STATE = "/var/lib/skyroster-sync";
      SKYROSTER_CALENDAR = "roster";
      NEXTCLOUD_URL = "https://${config.myServices.nextcloud.hostName}";
      NEXTCLOUD_USER = "zp";
      NTFY_SERVER = lib.optionalString config.myServices.alerts.enable config.myServices.alerts.server;
    };
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${pkgs.python3}/bin/python3 -I ${script} sync";
      StateDirectory = "skyroster-sync";
      StateDirectoryMode = "0700";
      LoadCredential = [
        "config:${config.age.secrets.skyroster-config.path}"
        "nextcloud:${config.age.secrets.skyroster-nextcloud.path}"
      ] ++ lib.optional config.myServices.alerts.enable "ntfy-topic:${config.age.secrets.ntfy-topic.path}";
      TimeoutStartSec = "5min";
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
  };

  systemd.timers.skyroster-sync = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "hourly";
      RandomizedDelaySec = "5min";
      Persistent = true;
    };
  };

  myServices.alerts.failureUnits = lib.mkIf config.myServices.alerts.enable [ "skyroster-sync" ];
}
