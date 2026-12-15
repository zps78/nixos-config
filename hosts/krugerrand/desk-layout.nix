# ../../hosts/krugerrand/desk-layout.nix
#
# Second desk (two Lenovo LT2223pwC on the dock, 2026-12-15): the layout
# depends on the lid, which niri's static output config can't express:
#   lid open   -> Lenovo L | laptop panel | Lenovo R   (screens centred on the panel)
#   lid closed -> Lenovo L | Lenovo R                   (niri turns the panel off)
# output.kdl holds the lid-closed layout; this user service watches the
# outputs every 2 s and, when the panel is on with both Lenovos present,
# moves them around it (niri msg output ... position - temporary, so the
# file stays the fallback). Other desks (TriCreate) are left alone.
{ config, lib, pkgs, ... }:

let
  niri = lib.getExe config.programs.niri.package;
  script = pkgs.writeShellScript "desk-layout" ''
    jq=${lib.getExe pkgs.jq}
    last=""
    while true; do
      if j=$(${niri} msg -j outputs 2>/dev/null); then
        n() { echo "$j" | $jq -r --arg s "$1" '[.[] | select(.serial == $s) | .name][0] // empty'; }
        l=$(n VN-983223); r=$(n VN-506623)   # left/right as they stand on the desk
        panel=$(echo "$j" | $jq -r '.["eDP-1"].logical // empty | "\(.width) \(.height)"')
        if [ -n "$l" ] && [ -n "$r" ]; then
          if [ -n "$panel" ]; then state="open $panel"; else state="closed"; fi
        else
          state="other"
        fi
        if [ "$state" != "$last" ]; then
          last=$state
          # another desk / undocked: remember it, so a re-dock re-applies
          if [ "$state" = other ]; then sleep 2; continue; fi
          # park both far right first: a moment of overlap while moving makes
          # niri auto-place the screen instead
          ${niri} msg output "$l" position set 20000 0
          ${niri} msg output "$r" position set 24000 0
          case "$state" in
            open*)
              set -- $panel; pw=$1; ph=$2
              y=$(( (ph - 1080) / 2 ))          # Lenovos centred on the panel's height
              ${niri} msg output "$l" position set 0 "$y"
              ${niri} msg output eDP-1 position set 1920 0
              # +1: at scale 1.2 the panel is 2133.33 px wide; 1920+2133 overlaps
              # by a fraction and niri then auto-places the screen (y=0)
              ${niri} msg output "$r" position set $(( 1920 + pw + 1 )) "$y"
              echo "lid open: Lenovo | panel | Lenovo" ;;
            closed)
              ${niri} msg output "$l" position set 0 0
              ${niri} msg output "$r" position set 1920 0
              echo "lid closed: Lenovo | Lenovo" ;;
          esac
          last=$state
        fi
      fi
      sleep 2
    done
  '';
in
{
  # a user unit for every user (zp now, sc after the handover): whoever has
  # the graphical session gets the layout
  systemd.user.services.desk-layout = {
    description = "Arrange the second desk's screens around the lid state";
    after = [ "graphical-session.target" ];
    partOf = [ "graphical-session.target" ];
    wantedBy = [ "graphical-session.target" ];
    serviceConfig = { ExecStart = "${script}"; Restart = "always"; RestartSec = 5; };
  };
}
