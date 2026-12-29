# ../../modules/apps-user/nextcloud-client.nix
#
# Nextcloud desktop sync client for kraken's https://cloud.jpc.onl
# (tailnet/LAN only for now). Runs as a systemd user service with the
# graphical session, starting minimised to the tray. The login is kept in
# the Secret Service (gnome-keyring on niri). Account and folders are set
# up in the client itself (~/.config/Nextcloud), not here.
#
# Offloading: put files in the synced folder, let them upload, then untick
# the folder in "Choose what to sync" - the local copy goes, the server
# keeps it. (Virtual files are still experimental on Linux.)
#
# KDE Qt Quick style: our qt6ct (the KDE-patched build, niri) makes Qt Quick
# windows use the "org.kde.desktop" style, which isn't installed - so the
# client's QML windows (the account wizard) silently failed to open. The
# wrapper puts that style and what it imports (Kirigami, Sonnet) on the
# client's QML path only; it then also follows the Noctalia theme.
{ config, pkgs, lib, ... }:

let
  kde = pkgs.kdePackages;
  qmlPath = lib.makeSearchPath "lib/qt-6/qml" [ kde.qqc2-desktop-style kde.kirigami.unwrapped kde.sonnet ];

  client = pkgs.symlinkJoin {
    name = "nextcloud-client-${pkgs.nextcloud-client.version}-kde-style";
    paths = [ pkgs.nextcloud-client ];
    nativeBuildInputs = [ pkgs.makeWrapper ];
    # D-Bus activation too (2026-12-29): the package's service file names its own binary, so
    # the systemd service's wrapper reached the client over D-Bus, which started the plain
    # one (no QML path: windows off the Noctalia theme) and the wrapper exited
    postBuild = ''
      wrapProgram $out/bin/nextcloud --prefix QML_IMPORT_PATH : ${qmlPath}
      svc=$out/share/dbus-1/services/com.nextcloudgmbh.Nextcloud.service
      grep -q "^Exec=${pkgs.nextcloud-client}/bin/nextcloud" "$svc" \
        || { echo "nextcloud-client: $svc no longer execs the package's binary - check the D-Bus fix" >&2; exit 1; }
      sed "s|^Exec=${pkgs.nextcloud-client}/bin/nextcloud|Exec=$out/bin/nextcloud|" "$svc" > svc.tmp
      rm "$svc" && mv svc.tmp "$svc"
    '';
    inherit (pkgs.nextcloud-client) meta;
  };
in
{
  options.myApps.nextcloud-client.enable =
    lib.mkEnableOption "Nextcloud desktop sync client";

  config = lib.mkIf config.myApps.nextcloud-client.enable {
    services.nextcloud-client = {
      enable = true;
      package = client;
      startInBackground = true;
    };
    # the service only runs the binary; this adds the launcher entry + icon
    home.packages = [ client ];
  };
}
