# ../../hosts/kraken/native-arrs.nix
#
# Apps moved out of their containers (karma-services.nix) into the NixOS
# modules, one by one, only when nixpkgs has the version the container ran
# (no one-way database migration): Radarr + Lidarr, Plex, Audiobookshelf
# (2026-11-29). The arrs below; Plex and Audiobookshelf at the end.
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

  # ── Plex (2026-11-29, nixpkgs = the container's 1.43.5.11079). Host network
  # as before (firewall ports stay in karma-services.nix). Same server
  # identity: the data folder is the container's; /config is bound too in
  # case a setting still holds a container path. GPU: the module allows all
  # devices and puts /run/opengl-driver/lib (NVIDIA's libcuda) on
  # LD_LIBRARY_PATH; MemoryDenyWriteExecute off because CUDA JIT-compiles
  # into executable memory (NVENC/NVDEC would silently fall back to CPU).
  # /transcode: the container's 16G tmpfs.
  {
    services.plex = {
      enable = true;
      user = "media";
      group = "users";
      dataDir = "${appdata}/plex/Library/Application Support";
      openFirewall = false;
    };
    systemd.services.plex = {
      unitConfig.RequiresMountsFor = [ appdata media ];
      serviceConfig = {
        BindPaths = [ "${appdata}/plex:/config" ] ++ map (d: "${media}/media/${d}:/${d}")
          [ "movies" "tvshows" "music" "chess" "trading" "volleyball" ];
        TemporaryFileSystem = "/transcode:size=16G,mode=1777";
        MemoryDenyWriteExecute = lib.mkForce false;
      };
    };
  }

  # ── Audiobookshelf (2026-11-29, nixpkgs = the container's 2.38.0). Like
  # the container: root (absdatabase.sqlite is root-owned), localhost:13378
  # only (the tunnel's audiobooks.jpc.onl route), and the container paths -
  # the database stores /metadata/... cover paths and /audiobooks... library
  # folders, so they are bound 1:1. Router base /audiobookshelf as before
  # (the package's default - the OIDC redirect URLs depend on it).
  {
    services.audiobookshelf = {
      enable = true;
      user = "root";
      group = "root";
      host = "127.0.0.1";
      port = 13378;
    };
    systemd.services.audiobookshelf = {
      environment = { CONFIG_PATH = "/config"; METADATA_PATH = "/metadata"; };
      unitConfig.RequiresMountsFor = [ appdata media ];
      serviceConfig.BindPaths = [
        "${appdata}/audiobookshelf:/config"
        "${appdata}/audiobookshelf/metadata:/metadata"
      ] ++ map (d: "${media}/media/${d}:/${d}") [ "audiobooks" "podcasts" "blinkist" ];
    };
  }
]
