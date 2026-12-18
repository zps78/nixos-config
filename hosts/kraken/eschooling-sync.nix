# ../../hosts/kraken/eschooling-sync.nix
#
# School calendar -> a Nextcloud calendar (name in the private config) (2026-12-18). Every 6 hours: log in
# to the school platform, fetch the current school year's annual calendar and mirror
# it - lessons (subject, room, teacher; back-to-back periods merged), assessments
# (red, reminders 48 h and 24 h before), holidays and breaks (free).
# New, moved or cancelled assessments from today on -> ntfy.
#
#   sudo systemctl start eschooling-sync ; journalctl -u eschooling-sync
#
# Platform URL, school address and calendar name: private config
# secrets/eschooling-config.age; login: secrets/eschooling-login.age (line 1 user,
# line 2 password). Nextcloud via the "skyroster" app password (same user, CalDAV).
# Non-login errors get a 12 h grace (failing-since in the state dir) before the
# unit fails and myServices.alerts reports it; an empty reply never deletes events.
{ config, lib, pkgs, ... }:

let
  script = ./eschooling-sync/eschool.py;
in
{
  age.secrets.eschooling-config.file = ../../secrets/eschooling-config.age;   # root 0400
  age.secrets.eschooling-login.file = ../../secrets/eschooling-login.age;     # root 0400

  systemd.services.eschooling-sync = {
    description = "School calendar -> Nextcloud calendar sync";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    environment = {
      ESCHOOL_STATE = "/var/lib/eschooling-sync";
      NEXTCLOUD_URL = "https://${config.myServices.nextcloud.hostName}";
      NEXTCLOUD_USER = "zp";
      NTFY_SERVER = lib.optionalString config.myServices.alerts.enable config.myServices.alerts.server;
    };
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${pkgs.python3}/bin/python3 -I ${script} sync";
      StateDirectory = "eschooling-sync";
      StateDirectoryMode = "0700";
      LoadCredential = [
        "config:${config.age.secrets.eschooling-config.path}"
        "login:${config.age.secrets.eschooling-login.path}"
        "nextcloud:${config.age.secrets.skyroster-nextcloud.path}"
      ] ++ lib.optional config.myServices.alerts.enable "ntfy-topic:${config.age.secrets.ntfy-topic.path}";
      TimeoutStartSec = "10min";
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

  systemd.timers.eschooling-sync = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = "*-*-* 00/6:20:00"; RandomizedDelaySec = "10min"; Persistent = true; };
  };

  myServices.alerts.failureUnits = lib.mkIf config.myServices.alerts.enable [ "eschooling-sync" ];
}
