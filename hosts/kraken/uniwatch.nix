# ../../hosts/kraken/uniwatch.nix
#
# University application watcher (2026-12-19). Every 2 hours: log in to the
# university portal, read the application-status page and compare it with the last
# check - the applications table (status, additional information), the additional-
# information details and the info notices. Any change -> high-priority ntfy with
# the lines that changed.
#
#   sudo systemctl start uniwatch ; journalctl -u uniwatch
#   state (last snapshot): /var/lib/uniwatch/snapshot.json
#
# Portal URLs and what to open: private config secrets/uniwatch-config.age; login:
# secrets/uniwatch-login.age (line 1 user, line 2 password). A refused login fails the
# unit at once; other errors (portal down/changed) after 6 h -> myServices.alerts.
{ config, lib, pkgs, ... }:

{
  age.secrets.uniwatch-config.file = ../../secrets/uniwatch-config.age;   # root 0400
  age.secrets.uniwatch-login.file = ../../secrets/uniwatch-login.age;     # root 0400

  systemd.services.uniwatch = {
    description = "University application status watcher";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    environment = {
      UNIWATCH_STATE = "/var/lib/uniwatch";
      NTFY_SERVER = lib.optionalString config.myServices.alerts.enable config.myServices.alerts.server;
    };
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${pkgs.python3}/bin/python3 -I ${./uniwatch/uniwatch.py} check";
      StateDirectory = "uniwatch";
      StateDirectoryMode = "0700";
      LoadCredential = [
        "config:${config.age.secrets.uniwatch-config.path}"
        "login:${config.age.secrets.uniwatch-login.path}"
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

  systemd.timers.uniwatch = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = "*-*-* 00/2:40:00"; RandomizedDelaySec = "10min"; Persistent = true; };
  };

  myServices.alerts.failureUnits = lib.mkIf config.myServices.alerts.enable [ "uniwatch" ];
}
