# ../../modules/apps-user/plex.nix
{ config, pkgs, lib, osConfig ? { }, ... }:

let
  # Hybrid Intel/NVIDIA (krugerrand): since niri renders on the dGPU
  # (8b32a1f, for the TriCreate dock), clients default to NVIDIA too, and
  # plex-desktop then shows a black window and dies a few seconds later
  # (2026-12-13; it rendered on Intel and worked until then). Pin it to the
  # iGPU: Mesa's EGL/GLX vendor + DRI_PRIME to the Intel render node. niri
  # copies the frames to the docked screens itself.
  hybrid = (osConfig.myHardware.gpuVendor or null) == "hybrid";
  plex =
    if hybrid then
      pkgs.symlinkJoin {
        name = "plex-desktop-igpu";
        paths = [ pkgs.plex-desktop ];
        nativeBuildInputs = [ pkgs.makeWrapper ];
        postBuild = ''
          wrapProgram $out/bin/plex-desktop \
            --set __EGL_VENDOR_LIBRARY_FILENAMES /run/opengl-driver/share/glvnd/egl_vendor.d/50_mesa.json \
            --set __GLX_VENDOR_LIBRARY_NAME mesa \
            --set DRI_PRIME pci-0000_00_02_0
        '';
      }
    else pkgs.plex-desktop;
in
{
  options.myApps.plex.enable =
    lib.mkEnableOption "Plex";

  # ----------------------
  # Packages
  # ----------------------
  config = lib.mkIf config.myApps.plex.enable {
    home.packages = [ plex ];
  };
}
