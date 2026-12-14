# ../../hosts/kraken/container-updates.nix
#
# The Podman containers follow their normal tags (:latest, EPG :master) with
# pull = "newer": every start - rebuild, reboot, restart - pulls a newer
# image if the registry has one. This weekly job restarts them one by one so
# they stay current without a rebuild, then prunes the old images.
# A failed restart -> ntfy (myServices.alerts).
#
# To hold an app on a version: image = "repo@sha256:<digest>" in its
# definition (media-services.nix / modules/services/stemdeck.nix).
{ config, lib, pkgs, ... }:

let
  # only autoStart ones: a restart would *start* an on-demand container
  # (strata.nix) - and `is-enabled` says yes to their static units
  units = map (n: "podman-${n}.service") (lib.attrNames
    (lib.filterAttrs (_: c: c.autoStart) config.virtualisation.oci-containers.containers));
in
{
  systemd.services.containers-update = {
    description = "Pull newer container images (restart each container)";
    path = [ config.systemd.package pkgs.podman ];
    serviceConfig.Type = "oneshot";
    restartIfChanged = false;                    # a long run must not hold up nixos-rebuild
    script = ''
      failed=""
      for u in ${lib.concatStringsSep " " units}; do
        systemctl is-enabled --quiet "$u" 2>/dev/null || continue
        echo "restarting $u"
        systemctl restart "$u" || failed="$failed $u"
        sleep 5
      done
      podman image prune -f >/dev/null || true
      [ -z "$failed" ] || { echo "failed:$failed"; exit 1; }
    '';
  };
  systemd.timers.containers-update = {
    wantedBy = [ "timers.target" ];
    # Sunday early morning: away from SnapRAID sync (01:00) and scrub (Mon 02:00)
    timerConfig = { OnCalendar = "Sun *-*-* 05:30:00"; Persistent = true; RandomizedDelaySec = "20m"; };
  };

  myServices.alerts.failureUnits = [ "containers-update" ];
}
