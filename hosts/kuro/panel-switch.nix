# ../../hosts/kuro/panel-switch.nix
#
# kuro can drive three screens at once. With the three TriCreate arms docked
# the built-in panel has to give up its slot, and `niri msg output eDP-1 off`
# doesn't do that: niri keeps the slot for any *connected* screen, and ignores
# a screen that found no free slot until it is plugged in again (niri 26.12).
#
# So this service tells the kernel the panel is unplugged while three or more
# external screens are connected, then re-plugs (in software) any arm that was
# skipped. With fewer than three it gives the panel back.
#
#   state now   journalctl -u panel-switch
#   keep the panel on (panel + two arms)   sudo systemctl stop panel-switch
{ lib, pkgs, ... }:

let
  script = pkgs.writeShellApplication {
    name = "panel-switch";
    runtimeInputs = [ pkgs.coreutils pkgs.systemd ];
    text = ''
      drm=''${DRM_DIR:-/sys/class/drm}

      get() { cat "$1" 2>/dev/null || true; }
      # Dock connectors come and go, so a failed write is not an error.
      put() { echo "$2" 2>/dev/null > "$1/status" || true; }

      panel() {
        for c in "$drm"/card*-eDP-*; do
          [ -e "$c/status" ] && echo "$c" && break
        done
        return 0
      }
      externals() {   # the connected ones
        for c in "$drm"/card*-*; do
          case $c in *-eDP-*|*-Writeback-*) continue ;; esac
          [ "$(get "$c/status")" = connected ] && echo "$c"
        done
        return 0
      }

      apply() {
        local p n arm
        p=$(panel); [ -n "$p" ] || return 0
        n=$(externals | wc -l)
        if [ "$n" -ge 3 ] && [ "$(get "$p/status")" = connected ]; then
          echo "$n external screens: panel off"
          put "$p" off
          sleep 2
          # Only here, right after freeing the slot: later on an arm can be off
          # on purpose (screen blanking).
          for arm in $(externals); do
            [ "$(get "$arm/enabled")" = disabled ] || continue
            echo "re-plugging ''${arm##*/}"
            put "$arm" off
            sleep 2
            put "$arm" detect
            sleep 2
          done
        elif [ "$n" -lt 3 ] && [ "$(get "$p/status")" = disconnected ]; then
          echo "$n external screens: panel on"
          put "$p" detect
        fi
      }

      # On stop: no screen may stay switched off.
      if [ "''${1:-}" = restore ]; then
        for c in "$drm"/card*-*; do
          [ "$(get "$c/status")" = disconnected ] && put "$c" detect
        done
        exit 0
      fi

      apply
      # Wait for screens to come or go. The 15 s timeout is a safety net: a
      # missed event must not leave kuro without a screen.
      udevadm monitor --udev --subsystem-match=drm | while true; do
        rc=0; read -r -t 15 _ || rc=$?
        if [ "$rc" -eq 0 ]; then
          while read -r -t 2 _; do :; done    # a dock reports its screens one by one
        elif [ "$rc" -le 128 ]; then
          echo "event monitor ended" >&2; exit 1
        fi
        apply
      done
    '';
  };
in
{
  systemd.services.panel-switch = {
    description = "Built-in panel off while three external screens are connected";
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      ExecStart = lib.getExe script;
      ExecStopPost = "${lib.getExe script} restore";
      Restart = "always";
      RestartSec = 5;
    };
  };
}
