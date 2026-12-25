# ../../modules/apps-system/fluidvoice.nix
#
# FluidVoice - local dictation (speech model on the machine, offline), Linux
# early beta: a closed x86-64 AppImage (releases:
# github.com/altic-dev/FluidVoice-Desktop). Not in nixpkgs.
#
# The AppImage is the flake input `fluidvoice-appimage` (flake.nix): the
# site's always-latest download link, pinned by flake.lock - `nix flake
# update fluidvoice-appimage` (or a full `nix flake update`) brings in new
# versions. Nothing to download or place by hand on any machine.
#
# What this adds:
#  - `fluidvoice [args]`: runs that AppImage as a native Wayland app (see
#    below); niri binds call `fluidvoice --toggle` (zp: Copilot key and
#    AltGr+Space, sc: AltGr+Space - home/users/*/niri/binds.kdl)
#  - AppImage support (binfmt hands AppImages to appimage-run), for running
#    other AppImages by hand
#  - niri only: the RemoteDesktop portal from xdg-desktop-portal-luminous, so
#    FluidVoice's automatic paste works (one-time permission dialog per app)
# The overlay's niri window rule lives in dotfiles/niri/window-rules.kdl.
#
# Native Wayland: the AppImage's GTK hook forces GDK_BACKEND=x11, and through
# xwayland-satellite the recording overlay has no transparency (black block +
# frame). The build unpacks the AppImage and switches that line to wayland -
# if a new version's hook no longer has it, the build fails instead of
# FluidVoice quietly going back to X11. On Wayland it needs WebKit's DMA-BUF
# renderer and compositing mode off - with DMA-BUF off alone it died silently
# (tested on kuro 2026-12-25).
#
# RemoteDesktop: on niri the default is xdg-desktop-portal-gnome's, which
# needs GNOME's compositor (org.gnome.Mutter.RemoteDesktop - niri doesn't
# provide it), so the gnome backend doesn't implement RemoteDesktop at all
# and FluidVoice's Ctrl+V went nowhere. luminous injects through niri's
# virtual keyboard/pointer protocols; tested on kuro 2026-12-25 (pastes after
# its permission dialog). Everything else stays on gnome/gtk. Fallback if
# luminous ever breaks: "none" there makes FluidVoice use niri's virtual
# keyboard directly (also tested), at the cost of no RemoteDesktop portal.
{ config, inputs, lib, pkgs, ... }:

let
  # Unpacked AppImage with the GTK hook switched to Wayland. Version unknown
  # (the input is the always-latest link); the lock's narHash is the identity.
  extracted = pkgs.appimageTools.extract {
    pname = "fluidvoice";
    version = "latest";
    src = inputs.fluidvoice-appimage;
    postExtract = ''
      hook=$out/apprun-hooks/linuxdeploy-plugin-gtk.sh
      chmod u+w $out/apprun-hooks "$hook"
      grep -q '^export GDK_BACKEND=x11' "$hook" \
        || { echo "fluidvoice: $hook no longer sets GDK_BACKEND=x11 - check the Wayland patch" >&2; exit 1; }
      substituteInPlace "$hook" --replace-fail 'export GDK_BACKEND=x11' 'export GDK_BACKEND=wayland'
    '';
  };

  launcher = pkgs.writeShellScriptBin "fluidvoice" ''
    export WEBKIT_DISABLE_DMABUF_RENDERER=1 WEBKIT_DISABLE_COMPOSITING_MODE=1
    # Text 1.2x (= VS Code zoom level 1): the app has no zoom setting and its
    # WebKit view takes no zoom from outside; GDK_DPI_SCALE grows its text
    # (not spacing or icons). Kept if the user's environment already sets it.
    export GDK_DPI_SCALE="''${GDK_DPI_SCALE:-1.2}"
    # `--`: appimage-run's getopts would take --toggle as its own option
    exec ${pkgs.appimage-run}/bin/appimage-run -w ${extracted} -- "$@"
  '';

  # Launcher + an app-list entry and icon (the AppImage's own .desktop file,
  # rewritten: it has no categories). StartupWMClass matches the window's
  # app-id, so the running window groups with the entry.
  fluidvoice = pkgs.symlinkJoin {
    name = "fluidvoice";
    paths = [
      launcher
      (pkgs.makeDesktopItem {
        name = "fluidvoice";
        desktopName = "FluidVoice";
        genericName = "Dictation";
        comment = "Local speech-to-text dictation";
        exec = "fluidvoice";
        icon = "fluidvoice";
        startupWMClass = "fluidvoice";
        categories = [ "Utility" "Accessibility" ];
        keywords = [ "dictation" "speech" "voice" "transcribe" ];
      })
    ];
    postBuild = ''
      install -Dm644 ${extracted}/usr/share/icons/hicolor/256x256/apps/fluidvoice.png \
        $out/share/icons/hicolor/256x256/apps/fluidvoice.png
    '';
  };
in
{
  options.myFeatures.fluidvoice.enable =
    lib.mkEnableOption "FluidVoice local dictation (AppImage beta from the fluidvoice-appimage flake input, native Wayland launcher, luminous RemoteDesktop portal on niri)";

  config = lib.mkIf config.myFeatures.fluidvoice.enable (lib.mkMerge [
    {
      programs.appimage = {
        enable = true;
        binfmt = true;
      };

      environment.systemPackages = [ fluidvoice ];
    }

    (lib.mkIf (config.myDesktop.stack == "niri") {
      xdg.portal.extraPortals = [ pkgs.xdg-desktop-portal-luminous ];
      xdg.portal.config.niri."org.freedesktop.impl.portal.RemoteDesktop" = "luminous";
    })
  ]);
}
