# ../../modules/apps-system/fluidvoice.nix
#
# FluidVoice - local dictation (speech model on the machine, offline), Linux
# early beta: a closed x86-64 AppImage downloaded by hand from
# fluidvoice.com/linux (releases: github.com/altic-dev/FluidVoice-Desktop)
# into each user's ~/Applications. Not in nixpkgs.
#
# What this adds:
#  - AppImage support (binfmt hands AppImages to appimage-run)
#  - `fluidvoice [args]`: runs the newest ~/Applications/FluidVoice*.AppImage
#    as a native Wayland app (see below); niri binds call `fluidvoice --toggle`
#    (zp: Copilot key, home/users/zp/niri/binds.kdl)
#  - niri only: the RemoteDesktop portal from xdg-desktop-portal-luminous, so
#    FluidVoice's automatic paste works (one-time permission dialog per app)
# The overlay's niri window rule lives in dotfiles/niri/window-rules.kdl.
#
# Native Wayland: the AppImage's GTK hook forces GDK_BACKEND=x11, and through
# xwayland-satellite the recording overlay has no transparency (black block +
# frame). Each version is unpacked once into ~/.cache/fluidvoice-wayland/
# <size-mtime> with that line switched to wayland. On Wayland it needs
# WebKit's DMA-BUF renderer and compositing mode off - with DMA-BUF off alone
# it died silently (tested on kuro 2026-12-25).
#
# RemoteDesktop: on niri the default is xdg-desktop-portal-gnome's, which
# needs GNOME's compositor (org.gnome.Mutter.RemoteDesktop - niri doesn't
# provide it), so the gnome backend doesn't implement RemoteDesktop at all
# and FluidVoice's Ctrl+V went nowhere. luminous injects through niri's
# virtual keyboard/pointer protocols; tested on kuro 2026-12-25 (pastes after
# its permission dialog). Everything else stays on gnome/gtk. Fallback if
# luminous ever breaks: "none" there makes FluidVoice use niri's virtual
# keyboard directly (also tested), at the cost of no RemoteDesktop portal.
{ config, lib, pkgs, ... }:

let
  fluidvoice = pkgs.writeShellScriptBin "fluidvoice" ''
    set -eu
    app=$(ls -t "$HOME"/Applications/FluidVoice*.AppImage 2>/dev/null | head -1 || true)
    if [ -z "$app" ]; then
      echo "no FluidVoice AppImage in ~/Applications" >&2
      ${pkgs.libnotify}/bin/notify-send "FluidVoice" "No FluidVoice AppImage in ~/Applications"
      exit 1
    fi
    base="''${XDG_CACHE_HOME:-$HOME/.cache}/fluidvoice-wayland"
    dir="$base/$(stat -c %s-%Y "$app")"
    if [ ! -x "$dir/AppRun" ]; then
      mkdir -p "$base"
      rm -rf "$base"/*                         # older versions, half-done unpacks
      ${pkgs.appimage-run}/bin/appimage-run -x "$dir.tmp" "$app" >/dev/null
      chmod -R u+w "$dir.tmp"
      hook="$dir.tmp/apprun-hooks/linuxdeploy-plugin-gtk.sh"
      grep -q '^export GDK_BACKEND=x11' "$hook"   # layout changed? stop rather than run it unpatched
      sed -i 's/^export GDK_BACKEND=x11/export GDK_BACKEND=wayland/' "$hook"
      mv "$dir.tmp" "$dir"
    fi
    export WEBKIT_DISABLE_DMABUF_RENDERER=1 WEBKIT_DISABLE_COMPOSITING_MODE=1
    # `--`: appimage-run's getopts would take --toggle as its own option
    exec ${pkgs.appimage-run}/bin/appimage-run -w "$dir" -- "$@"
  '';
in
{
  options.myFeatures.fluidvoice.enable =
    lib.mkEnableOption "FluidVoice local dictation (AppImage beta, native Wayland launcher, luminous RemoteDesktop portal on niri)";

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
