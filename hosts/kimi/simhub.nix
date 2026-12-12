# ../../hosts/kimi/simhub.nix
#
# SimHub (Windows, installed by hand in gt's Wine prefix ~/.wine-simhub) as
# the sim rig's appliance app:
#  - starts with gt's niri session (user service) and stays running - the
#    shakers, the Arduino and the dash need it even with no stream open
#  - a "SimHub" app in Moonlight: starts it if it isn't running, then
#    raises its main window. Quitting the app in Moonlight leaves SimHub
#    running (no undo).
# Moonlight's apps are declared here, so Sunshine no longer reads gt's
# hand-made ~/.config/sunshine/apps.json (its "Low Res Desktop" was an X11
# xrandr leftover, "Steam Big Picture" pointed at a Steam kimi doesn't have).
{ config, lib, pkgs, ... }:

let
  sa = import ../../modules/desktop/stream-apps/lib.nix { inherit config lib pkgs; };

  prefix = "/home/gt/.wine-simhub";
  exe = "${prefix}/drive_c/Program Files (x86)/SimHub/SimHubWPF.exe";
  wine = pkgs.wineWow64Packages.staging;          # the same Wine as myFeatures.wine (the prefix's)
  niri = lib.getExe config.programs.niri.package;
  jq = lib.getExe pkgs.jq;

  # Tile in the house style (stream-apps/lib.nix mkTile takes an SVG): SimHub's
  # own 256 px icon, from SimHubWPF.exe (wrestool/icotool, 2026-12-12)
  logoSvg = pkgs.runCommand "simhub-logo.svg" { } ''
    b=$(base64 -w0 ${./simhub-icon.png})
    printf '%s' "<svg xmlns='http://www.w3.org/2000/svg' xmlns:xlink='http://www.w3.org/1999/xlink' width='256' height='256'><image width='256' height='256' xlink:href='data:image/png;base64,$b'/></svg>" > $out
  '';
  tile = sa.mkTile { name = "simhub"; label = "SimHub"; inherit logoSvg; };

  # Moonlight "SimHub": start if needed, then focus the main window (titled
  # "SimHub - <game>"; the others are its small tool windows). SimHub may
  # also have been opened from the launcher - then it's not the service's,
  # so check the process, not the unit.
  launch = pkgs.writeShellScript "simhub-moonlight" ''
    if ! ${pkgs.procps}/bin/pgrep -f 'SimHubWPF\.exe' >/dev/null; then
      systemctl --user start simhub.service
    fi
    for i in $(seq 1 90); do
      id=$(${niri} msg -j windows | ${jq} -r '
        [ .[] | select(.app_id == "simhubwpf.exe") ]
        | (map(select(.title | startswith("SimHub -"))) + .) | .[0].id // empty')
      if [ -n "$id" ]; then exec ${niri} msg action focus-window --id "$id"; fi
      sleep 1
    done
    echo "SimHub window didn't appear" >&2
  '';

  # The dummy plug runs 1920x1280 (3:2, kuro's screen - niri/output.kdl). A
  # 16:9 client (1080p) then got that picture letterboxed. Sunshine hands each
  # app's prep-cmd the client's size: switch the plug to it on start (a mode
  # from its EDID if there is one, else a custom mode - i915 + the passive plug
  # take those), back to the configured mode on quit. 60 Hz (the plug), and
  # nothing above 2560x1600 (UHD 630 encode budget) - those keep 1920x1280.
  streamMode = pkgs.writeShellScript "kimi-stream-mode" ''
    out=HDMI-A-2
    w=''${SUNSHINE_CLIENT_WIDTH:-0} h=''${SUNSHINE_CLIENT_HEIGHT:-0}
    if [ "$1" = restore ] || [ "$w" -le 0 ] || [ "$h" -le 0 ] || [ "$w" -gt 2560 ] || [ "$h" -gt 1600 ]; then
      exec ${niri} msg output $out custom-mode 1920x1280@60
    fi
    ${niri} msg output $out mode "''${w}x''${h}@60" 2>/dev/null \
      || ${niri} msg output $out custom-mode "''${w}x''${h}@60"
  '';
  modePrep = [ { do = "${streamMode} client"; undo = "${streamMode} restore"; } ];
in
{
  # GT7 telemetry: SimHub asks the PS5 (192.168.1.5, port 33739) and the PS5
  # streams UDP back to port 33740 - open it, or the data may be dropped
  networking.firewall.allowedUDPPorts = [ 33740 ];

  home-manager.users.gt.systemd.user.services.simhub = {
    Unit = {
      Description = "SimHub (Wine)";
      After = [ "graphical-session.target" ];
      PartOf = [ "graphical-session.target" ];
    };
    Service = {
      Environment = [ "WINEPREFIX=${prefix}" ];
      # already running (opened from the launcher, or before a rebuild that
      # (re)starts this unit)? then skip instead of a second instance
      ExecCondition = "${pkgs.runtimeShell} -c '! ${pkgs.procps}/bin/pgrep -f SimHubWP[F][.]exe'";   # [F]: don't match this command line itself
      ExecStart = "${wine}/bin/wine \"${exe}\"";
      Restart = "on-failure";
      RestartSec = 10;
    };
    Install.WantedBy = [ "graphical-session.target" ];
  };

  services.sunshine.applications.apps = [
    { name = "Desktop"; image-path = "desktop.png"; prep-cmd = modePrep; }
    { name = "SimHub"; image-path = "${tile}"; detached = [ "${launch}" ]; prep-cmd = modePrep; }
  ];
}
