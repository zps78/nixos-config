# ../../hosts/kraken/native-arrs.nix
#
# Apps moved out of their containers (media-services.nix) into the NixOS
# modules, one by one, only when nixpkgs has the version the container ran
# (no one-way database migration): Radarr + Lidarr, Plex, Audiobookshelf
# (2026-11-29), Sonarr (2026-12-01: nixpkgs' v5 pre-release, started from the
# v4 database in @pre-sonarr-v5 because the briefly-run container 3041 had
# migrated past what 2997 knows). The arrs below; Plex and Audiobookshelf at the end.
#
# Kept 1:1 so nothing inside the apps changes:
#   - same data folder (the container's /config) and user (media:users = 99:100)
#   - same paths: BindPaths show the service the container's mount points
#     (/movies, /music, /downloads, /data/usenet, /scratch), so root folders,
#     download-client paths and the database stay valid
#   - same network: inside the airvpn namespace (VPN-Confinement), so they
#     still reach qBittorrent/SABnzbd/Prowlarr on localhost; LAN access and
#     the Homepage tiles via media-services.nix's vpnPorts mapping
# Rollback: drop the app from nativeVpnApps in media-services.nix and put
# its container back (git history) - the data folder is the same.
{ lib, pkgs, inputs, ... }:

let
  appdata = "/srv/appdata";
  media = "/mnt/user/media-server";

  # the container's volumes, as BindPaths
  common = [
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
  sabnzbdSecret = ../../secrets/sabnzbd-secrets.age;
  sabnzbdNative = builtins.pathExists sabnzbdSecret;   # same check in media-services.nix
in
lib.mkMerge [
  (app "sonarr" "${media}/media/tvshows:/tvshows")
  (app "radarr" "${media}/media/movies:/movies")
  (app "lidarr" "${media}/media/music:/music")

  # ── Prowlarr (2026-12-12, 3.1.0.5799 = container). nixos-unstable still had
  # 3.0.2 and servarr DB migrations are one-way, so the package comes from
  # nixpkgs-master until unstable catches up (then this falls back by itself).
  # The module runs it as a DynamicUser in /var/lib/prowlarr; here it is media
  # in the container's data folder instead, like the other arrs. /config is
  # bound too in case a setting still holds the container path (appData was
  # /config). Custom definitions (AudioBook Bay) live in Definitions/Custom.
  (let
    master = inputs.nixpkgs-master.legacyPackages.${pkgs.stdenv.hostPlatform.system}.prowlarr;
    pkg = if lib.versionOlder pkgs.prowlarr.version "3.1.0.5799" then master else pkgs.prowlarr;
    dir = "${appdata}/prowlarr";
  in {
    services.prowlarr = {
      enable = true;
      package = pkg;
      openFirewall = false;              # the namespace's port mapping does that
    };
    systemd.services.prowlarr = {
      vpnConfinement = { enable = true; vpnNamespace = "airvpn"; };
      after = [ "airvpn.service" ];
      requires = [ "airvpn.service" ];
      wantedBy = [ "airvpn.service" ];
      unitConfig.RequiresMountsFor = lib.mkForce [ dir ];
      serviceConfig = {
        DynamicUser = lib.mkForce false;
        User = "media";
        Group = "users";
        StateDirectory = lib.mkForce [ ];
        ExecStart = lib.mkForce "${lib.getExe pkg} -nobrowser -data=${dir}";
        BindPaths = [ "${dir}:/config" ];
        # Prowlarr sends everything through its global proxy (squid); .NET's
        # WebProxy bypass check registers for network changes over netlink,
        # which the module's sandbox blocked ("Definition update failed:
        # Address family not supported", 2026-12-12)
        RestrictAddressFamilies = lib.mkForce [ "AF_INET" "AF_INET6" "AF_UNIX" "AF_NETLINK" ];
      };
    };
  })

  # ── Bazarr (2026-11-29, 1.6.2 = container). VPN namespace like the arrs
  # (talks to Sonarr/Radarr on localhost); its path mappings translate
  # /tvshows, /movies -> /data/media/..., so /data/media is bound 1:1, and
  # /config for its backup folder setting. Its module emits a few settings
  # as env vars (port 6767, no self-update, no analytics) - same as before.
  (lib.recursiveUpdate (app "bazarr" "${media}/media:/data/media") {
    systemd.services.bazarr.serviceConfig.BindPaths = lib.mkForce [ "${media}/media:/data/media" "${appdata}/bazarr:/config" ];
  })

  # ── Seerr (2026-11-29, 3.5.2 = container). localhost:5055 for the tunnel's
  # seerr.jpc.onl (behind Access) + LAN as before (firewall in
  # media-services.nix). The module wants DynamicUser + /var/lib/seerr; kept
  # in the container's folder instead, as media (ownership fixed once, it
  # was the container's uid 1000). Sonarr/Radarr: the container reached
  # them at 192.168.1.10, which doesn't work from the host itself for the
  # VPN namespace's port mappings - so the namespace address 192.168.15.1,
  # rewritten at every start (karma-fixup would write .10 again).
  {
    services.seerr = {
      enable = true;
      port = 5055;
      configDir = "${appdata}/seerr";
    };
    systemd.services.seerr = {
      after = [ "airvpn.service" "plex.service" ];
      unitConfig.RequiresMountsFor = [ appdata ];
      serviceConfig = {
        DynamicUser = lib.mkForce false;
        User = "media";
        Group = "users";
        ReadWritePaths = [ "${appdata}/seerr" ];
        ExecStartPre = [
          "+${pkgs.coreutils}/bin/chown -R media:users ${appdata}/seerr"
          (toString (pkgs.writeShellScript "seerr-arr-addresses" ''
            f=${appdata}/seerr/settings.json
            t=$(${pkgs.coreutils}/bin/mktemp)
            ${pkgs.jq}/bin/jq '(.sonarr[], .radarr[]) |= (if .hostname == "192.168.1.10" then .hostname = "192.168.15.1" else . end)' "$f" > "$t" && cat "$t" > "$f"
            rm -f "$t"
          ''))
        ];
      };
    };
  }

  # ── Tautulli (2026-11-29, 2.19.1 = container). Host network now: port
  # 8030 directly (the container mapped 8030 -> 8181), firewall in
  # media-services.nix (LAN + Podman's network for Kometa). config.ini
  # holds /config/... paths (logs, backups, cache) -> /config bound.
  {
    services.tautulli = {
      enable = true;
      user = "media";
      group = "users";
      dataDir = "${appdata}/tautulli";
      configFile = "${appdata}/tautulli/config.ini";
      port = 8030;
      openFirewall = false;
    };
    systemd.services.tautulli = {
      after = [ "plex.service" ];
      unitConfig.RequiresMountsFor = [ appdata ];
      serviceConfig.BindPaths = [ "${appdata}/tautulli:/config" ];
    };
  }

  # ── SABnzbd (5.1.3 = container), settings in Nix: only what differs from
  # a fresh 5.1.3 config (diffed 2026-11-29), the rest are SABnzbd's
  # defaults. allowConfigWrite: SABnzbd keeps writing small things to its ini
  # while running (a read-only one gave "Cannot write to INI file" errors in
  # the log and web UI, 2026-11-29), so the ini stays writable - but at every
  # start these settings + the secret are merged on top again, so whatever is
  # set here always wins; web-UI changes only persist for keys not set here.
  # Secrets (api_key, nzb_key, the server login) come from
  # secrets/sabnzbd-secrets.age, an ini fragment merged on top. Queue and
  # history (admin/) and logs stay in the container's data folder.
  # VPN namespace + /data/usenet as before; switches over (and the container
  # goes) as soon as that secret exists in the repo.
  (lib.mkIf sabnzbdNative {
    age.secrets.sabnzbd-secrets = {
      file = sabnzbdSecret;
      owner = "media";
      group = "users";
      mode = "0400";
    };
    services.sabnzbd = {
      enable = true;
      user = "media";
      group = "users";
      configFile = null;
      allowConfigWrite = true;
      secretFiles = [ "/run/agenix/sabnzbd-secrets" ];
      settings = {
        misc = {
          host = "::";                                   # inside the namespace; the port mapping reaches it
          config_conversion_version = 5;                 # as now - 4 (module default) would re-run a conversion on a read-only config
          cache_limit = "1G";                            # module defaults differ from the old values
          bandwidth_perc = 100;
          port = 8080;
          url_base = "/sabnzbd";                         # the arrs use localhost:8080/sabnzbd
          host_whitelist = [ "kraken" "localhost" ];
          local_ranges = [ "192.168.1.0/24" "100.64.0.0/10" "172.16.0.0/12" "192.168.15.0/24" ];
          verify_xff_header = false;
          admin_dir = "${appdata}/sabnzbd/admin";        # queue + history
          log_dir = "${appdata}/sabnzbd/logs";
          download_dir = "/data/usenet/incomplete";
          complete_dir = "/data/usenet/complete";
          download_free = "";
          # completed downloads: dirs 775, files 664 - files out of RAR archives
          # otherwise keep the archive's modes (-rw-------, 2026-11-29), which NFS
          # clients (zp on kuro) can't read
          permissions = "775";
          direct_unpack = true;
          direct_unpack_tested = true;
          enable_multipar = true;
          disable_par2cmdline = false;
          backup_for_duplicates = true;
          empty_postproc = false;
          history_retention_number = 1;
          refresh_rate = 1;
          notified_new_skin = 2;
          interface_settings = ''{"dateFormat":"fromNow","extraQueueColumns":[],"extraHistoryColumns":[],"displayCompact":false,"displayFullWidth":false,"displayTabbed":true,"confirmDeleteQueue":true,"confirmDeleteHistory":true,"keyboardShortcuts":true}'';
        };
        servers."news.newshosting.com" = {
          name = "news.newshosting.com";
          displayname = "Newshosting";
          host = "news.newshosting.com";
          port = 563;
          connections = 30;                              # was 8 (karma); 2.5G LAN link, 10G line - see how fast it gets
          timeout = 60;
          ssl = true;
          ssl_verify = 2;                                # as before ("allow injection")
          pipelining_requests = 2;
          expire_date = "";                              # module default null would be written as "None"
          # username + password: secrets/sabnzbd-secrets.age
        };
        # Backup server (free with the Newshosting renewal, 2026-11-29): its own
        # backbone, not Omicron like Newshosting/Easynews, so articles taken
        # down there are often still here. Priority 1 = only for what
        # Newshosting is missing; optional = a Tweaknews outage never stalls a
        # download. Account allows 60 connections, unlimited.
        servers."newshosting.tweaknews.eu" = {
          name = "newshosting.tweaknews.eu";
          displayname = "Tweaknews (backup)";
          host = "newshosting.tweaknews.eu";
          port = 563;
          connections = 30;                              # same as Newshosting: a taken-down release comes almost entirely from here
          timeout = 60;
          ssl = true;
          priority = 1;
          optional = true;
          pipelining_requests = 2;
          expire_date = "";
          # username + password: secrets/sabnzbd-secrets.age
        };
        categories = let
          cat = name: order: extra: { inherit name order; pp = ""; script = "Default"; dir = ""; newzbin = ""; priority = -100; } // extra;
        in {
          "*" = cat "*" 0 { pp = 3; script = "None"; priority = 0; };
          movies = cat "movies" 1 { };
          tv = cat "tv" 2 { };
          audio = cat "audio" 3 { };
          software = cat "software" 4 { };
          sonarr = cat "sonarr" 0 { };
          radarr = cat "radarr" 0 { };
          lidarr = cat "lidarr" 0 { };
          lazylibrarian = cat "lazylibrarian" 0 { };
          shelfmark = cat "shelfmark" 0 { };
        };
      };
    };
    systemd.services.sabnzbd = {
      vpnConfinement = { enable = true; vpnNamespace = "airvpn"; };
      after = [ "airvpn.service" ];
      requires = [ "airvpn.service" ];
      wantedBy = [ "airvpn.service" ];
      restartTriggers = [ (builtins.hashFile "sha256" sabnzbdSecret) ];
      unitConfig.RequiresMountsFor = [ appdata "/mnt/scratch" ];
      serviceConfig.BindPaths = [ "/mnt/scratch/usenet:/data/usenet" ];
    };
  })

  # ── Plex (2026-11-29, nixpkgs = the container's 1.43.5.11079). Host network
  # as before (firewall ports stay in media-services.nix). Same server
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

  # ── DNS inside the airvpn namespace (2026-12-13). VPN-Confinement binds the
  # namespace's resolv.conf onto /etc/resolv.conf, but systemd follows the
  # symlinks, so the bind lands on /run/systemd/resolve/stub-resolv.conf.
  # resolved replaces that file (write + rename) whenever DNS config changes
  # (Tailscale, links), which drops the bind in the service's mount namespace
  # -> the service sees nameserver 127.0.0.53, unreachable in the namespace,
  # and every lookup fails until it restarts (Radarr/Sonarr/Lidarr: all
  # lookups failing since soon after the Dec 8 boot; NZB grabs from indexers
  # and metadata died). Fix: cover the whole /run/systemd/resolve directory
  # (never replaced) with our own, holding a copy of the namespace's
  # resolv.conf - also hides resolved's varlink socket, so nss-resolve can't
  # resolve through the host (outside the VPN).
  {
    systemd.services = lib.genAttrs
      ([ "sonarr" "radarr" "lidarr" "bazarr" "prowlarr" ] ++ lib.optional sabnzbdNative "sabnzbd")
      (_: { serviceConfig.BindReadOnlyPaths = [ "/run/airvpn-resolve:/run/systemd/resolve" ]; })
      // {
        airvpn.serviceConfig.ExecStartPost = [
          "${pkgs.coreutils}/bin/install -D -m 0644 /etc/netns/airvpn/resolv.conf /run/airvpn-resolve/stub-resolv.conf"
        ];
      };
  }
]
