# ../../modules/apps-user/guitar.nix
#
# Playing guitar through the computer (an audio interface such as the
# Focusrite Scarlett 2i2 - class-compliant, PipeWire picks it up as is):
#   alsa-scarlett-gui   the Scarlett's control panel (Focusrite Control is
#                       Windows/macOS only): gain, Air, Inst, 48V, direct
#                       monitor mix, routing, and turning MSD mode off on a
#                       new 4th-gen unit
#   qpwgraph            see/route PipeWire connections
#   Guitarix            standalone amp + effects rack (with tuner)
#   LV2 plug-ins        for Ardour (myApps.ardour): Neural Amp Modeler,
#                       Ratatouille (NAM/IR loader), GxPlugins, LSP, x42
#
# Latency: no system-wide PipeWire change (a fixed small quantum costs
# battery all the time). Guitarix asks for 128 frames (~2.7 ms at 48 kHz)
# while it runs; Ardour sets its own buffer in its audio/MIDI setup.
# Guitarix is a JACK program: like Ardour it gets PipeWire's libjack
# (what `pw-jack guitarix` does), baked in so the desktop entry works.
{ config, pkgs, lib, ... }:

let
  guitarix = pkgs.symlinkJoin {
    name = "guitarix-pw-jack-${pkgs.guitarix.version}";
    paths = [ pkgs.guitarix ];
    nativeBuildInputs = [ pkgs.makeWrapper ];
    postBuild = ''
      for f in $out/bin/*; do
        wrapProgram "$f" \
          --prefix LD_LIBRARY_PATH : "${pkgs.pipewire.jack}/lib" \
          --set-default PIPEWIRE_LATENCY "128/48000"
      done
    '';
  };
in
{
  options.myApps.guitar.enable =
    lib.mkEnableOption "guitar playing/recording tools (Scarlett control, Guitarix, amp-sim LV2 plug-ins)";

  # ----------------------
  # Packages
  # ----------------------
  config = lib.mkIf config.myApps.guitar.enable {
    home.packages = with pkgs; [
      alsa-scarlett-gui
      qpwgraph
      guitarix
      # LV2 plug-ins (found by Ardour/Carla through LV2_PATH below)
      neural-amp-modeler-lv2
      ratatouille-lv2
      gxplugins-lv2
      lsp-plugins
      x42-plugins
    ];

    # home-manager installs into the per-user profile, which plug-in hosts
    # don't search by default
    home.sessionVariables.LV2_PATH =
      "$HOME/.lv2:/etc/profiles/per-user/$USER/lib/lv2:$HOME/.nix-profile/lib/lv2:/run/current-system/sw/lib/lv2";
  };
}
