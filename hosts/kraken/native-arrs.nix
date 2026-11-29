# ../../hosts/kraken/native-arrs.nix
#
# Arrs moved out of their linuxserver containers (karma-services.nix) into
# the NixOS modules, one by one (2026-11-29: Radarr + Lidarr - nixpkgs had
# exactly the versions the containers ran, so no database migration).
#
# Kept 1:1 so nothing inside the apps changes:
#   - same data folder (the container's /config) and user (media:users = 99:100)
#   - same paths: BindPaths show the service the container's mount points
#     (/movies, /music, /downloads, /data/usenet, /scratch), so root folders,
#     download-client paths and the database stay valid
#   - same network: inside the airvpn namespace (VPN-Confinement), so they
#     still reach qBittorrent/SABnzbd/Prowlarr on localhost; LAN access and
#     the Homepage tiles via karma-services.nix's vpnPorts mapping
# Rollback: drop the app from nativeVpnApps in karma-services.nix and put
# its container back (git history) - the data folder is the same.
{ lib, ... }:

let
  appdata = "/srv/appdata/karma";
  media = "/mnt/user/media-server";

  # the container's volumes, as BindPaths
  common = [
    "${media}/torrents/complete:/downloads"
    "/mnt/scratch/usenet:/data/usenet"
    "/mnt/scratch:/scratch"
  ];

  app = name: library: {
    services.${name} = {
      enable = true;
      user = "media";
      group = "users";
      dataDir = "${appdata}/${name}";
      openFirewall = false;              # the namespace's port mapping does that
    };
    systemd.services.${name} = {
      vpnConfinement = { enable = true; vpnNamespace = "airvpn"; };
      after = [ "airvpn.service" ];
      requires = [ "airvpn.service" ];
      wantedBy = [ "airvpn.service" ];   # back up whenever the namespace restarts
      unitConfig.RequiresMountsFor = [ appdata media "/mnt/scratch" ];
      serviceConfig.BindPaths = common ++ [ library ];
    };
  };
in
lib.mkMerge [
  (app "radarr" "${media}/media/movies:/movies")
  (app "lidarr" "${media}/media/music:/music")
]
