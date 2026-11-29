# ../../hosts/kraken/arr-scripts.nix
#
# karma's two User Scripts as systemd timers (MOVE-DAY.md), see
# arr-scripts/arr_maintenance.py:
#   arr-backlog-search  every minute: one missing-item search, alternating
#                       Radarr / Sonarr (karma's limited-backlog-search)
#   arr-fix-year        every 20 min: Sonarr's "Title ()" folders
#                       (karma's fix-empty-year-folders)
# API calls only (no media folders read - the HDDs can sleep). API keys are
# read from the apps' config.xml at run time, so no secret here. Runs as
# root because ntfy-send reads the root-only topic secret (flagged series).
{ pkgs, ... }:

let
  script = pkgs.writers.writePython3 "arr-maintenance" {
    flakeIgnore = [ "E501" "W503" ];
  } (builtins.readFile ./arr-scripts/arr_maintenance.py);

  job = mode: {
    description = "arr maintenance: ${mode}";
    after = [ "podman-sonarr.service" "podman-radarr.service" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${script} ${mode}";
      StateDirectory = "arr-scripts";
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateTmp = true;
      NoNewPrivileges = true;
    };
  };
in
{
  systemd.services.arr-backlog-search = job "backlog";
  systemd.services.arr-fix-year = job "fix-year";

  systemd.timers.arr-backlog-search = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = "minutely"; AccuracySec = "10s"; };
  };
  systemd.timers.arr-fix-year = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = "*:00/20"; RandomizedDelaySec = "60"; };
  };
}
