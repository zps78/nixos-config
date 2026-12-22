# ../../hosts/kraken/media-services.nix
#
# The media apps that came from karma: what's still a container
# Kometa, Calibre-Web-Automated, LibreSeerr, LazyLibrarian, Threadfin, ytdl,
# fr24feed...), plus the shared pieces for the native ones (native-arrs.nix):
# VPN port mapping, firewall, NFS exports, Homepage tiles.
# App data: /srv/appdata/<app> (in /srv/appdata/karma/<app> until 2026-12;
# moved out so nothing in use looks like a leftover backup).
#
# Images follow their normal tags with pull = "newer" since 2026-12-08
# (container-updates.nix); on move day they were pinned 1:1 to karma's.
#
# History - MOVE DAY, 1:1: karma's Plex and download group as Podman containers with
# the same images (pinned to the digests karma ran), the same container
# paths and the same uid/gid (99:100 = media:users), so no app setting
# changes: the arrs keep talking to each other and to qBittorrent/SABnzbd
# via localhost (they share kraken's VPN namespace "airvpn", like karma's
# gluetun container), Plex keeps its library paths (/movies, /tvshows...).
#
# Switch: arrayInstalled. false (until the disks are in): containers are
# defined but never start, nothing references the array. true (move day,
# after a read-only import + check): imports disk1-5, mergerfs at
# /mnt/user, containers start at boot.
#
# Appdata came from karma-copy (then /srv/appdata/karma/<app>); the final
# sync ran with karma's containers stopped. Converting to native
# services / the downloads+library layout comes later (MOVE-DAY.md).
{ config, lib, pkgs, ... }:

let
  arrayInstalled = true;   # 2026-11-27: disks in kraken, read-only import checked clean

  appdata = "/srv/appdata";
  media = "/mnt/user/media-server";
  disks = [ "disk1" "disk2" "disk3" "disk4" "disk5" ];

  # linuxserver.io settings as on karma
  lsio = { PUID = "99"; PGID = "100"; UMASK = "022"; TZ = config.time.timeZone; };

  # web UI port of each container in the VPN namespace (host port = app
  # port, mapped into the namespace by VPN-Confinement)
  vpnPorts = {
    sabnzbd = 8080; sonarr = 8989; radarr = 7878; lidarr = 8686; prowlarr = 9696;
    bazarr = 6767; lazylibrarian = 5299; byparr = 8191; ytdl = 17442;
    shelfmark = 8084;
  };

  # a container inside the VPN namespace: reaches the others (and the
  # native qBittorrent) on localhost, DNS through the tunnel
  inVpn = c: c // {
    autoStart = arrayInstalled;
    extraOptions = [ "--network=ns:/run/netns/airvpn" "--dns=10.128.0.1" ];
  };

  # the rest of karma's apps, on Podman's default network, published on
  # the same host ports as on karma (so their mutual references only change
  # .5 -> .10, see karmaFixup)
  bridgeApps = [ "kometa" "calibre-web-automated" "libreseerr"
                 "threadfin" "epg" "fr24feed" ];   # audiobookshelf, seerr, squid: native

  # VPN apps now native NixOS services (hosts/kraken/native-arrs.nix) - they
  # keep their port mapping and Homepage tile here, but no container
  # SABnzbd only once its agenix secret exists (native-arrs.nix, same check)
  sabnzbdNative = builtins.pathExists ../../secrets/sabnzbd-secrets.age;
  nativeVpnApps = [ "sonarr" "radarr" "lidarr" "bazarr" "prowlarr" ] ++ lib.optional sabnzbdNative "sabnzbd";
  vpnContainers = lib.subtractLists nativeVpnApps (lib.attrNames vpnPorts);

  containerNames = [ "plex-auto-languages" ]   # plex: native (native-arrs.nix)
                  ++ vpnContainers ++ bridgeApps;

  # karma's squid (home-IP proxy for Byparr/1337x), with the VPN namespace
  # (Byparr's new origin) instead of Docker's bridge as the allowed source.
  # Native NixOS squid since 2026-11-29 (was the ubuntu/squid container);
  # no cache, so the version jump didn't matter.
  squidConfText = ''
    pid_filename /run/squid.pid
    cache_effective_user squid
    http_port 192.168.15.5:3128
    acl vpn_ns        src 192.168.15.0/24
    acl safe_ports    port 80 443
    acl ssl_ports     port 443
    acl connect_m     method CONNECT
    acl private_dst   dst 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 100.64.0.0/10 127.0.0.0/8 0.0.0.0/8 fc00::/7 fe80::/10 ::1
    http_access deny !safe_ports
    http_access deny connect_m !ssl_ports
    http_access deny private_dst
    http_access allow vpn_ns
    http_access deny all
    cache deny all
    dns_nameservers 94.140.14.14 94.140.15.15
    via off
    forwarded_for delete
    access_log none
    cache_log /var/log/squid/cache.log          # /dev/stderr is the journal socket under systemd - squid can't open it
    coredump_dir none
  '';

  # Move day, AFTER the final karma-copy and BEFORE flipping arrayInstalled:
  # rewrite karma's address (and its gluetun ports) in the copied configs.
  # Idempotent; a later karma-copy run would undo it (run this again then).
  karmaFixup = pkgs.writeShellScriptBin "karma-fixup" ''
    set -eu
    A=${appdata}
    # rewrite in place, keeping owner and mode
    edit() { f=$1; shift; t=$(mktemp); "$@" < "$f" > "$t" && cat "$t" > "$f"; rm -f "$t"; }
    edit $A/tautulli/config.ini sed -E 's|^pms_ip = .*|pms_ip = 192.168.1.10|; s|^pms_url = .*|pms_url = http://192.168.1.10:32400|'
    edit $A/kometa/config.yml sed -E 's|http://192\.168\.1\.5:1060|http://192.168.1.10:8989|g; s|http://192\.168\.1\.5:1070|http://192.168.1.10:7878|g; s#http://192\.168\.1\.5:(32400|8030)#http://192.168.1.10:\1#g'
    edit $A/seerr/settings.json ${pkgs.jq}/bin/jq '.plex.ip = "192.168.1.10"
      | .sonarr |= map(.hostname = "192.168.1.10" | if .port == 1060 then .port = 8989 else . end)
      | .radarr |= map(.hostname = "192.168.1.10" | if .port == 1070 then .port = 7878 else . end)'
    edit $A/libreseerr/config.json ${pkgs.jq}/bin/jq '(.ebook.url, .audiobook.url) |= sub("192\\.168\\.1\\.5:1090"; "192.168.1.10:5299")'
    for f in $A/threadfin/config/settings.json $A/threadfin/config/data/threadfin.xml $A/threadfin/config/data/threadfin.m3u; do
      [ -f "$f" ] && edit "$f" sed 's|192\.168\.1\.5:80\([56]0\)|192.168.1.10:80\1|g'
    done
    # Plex's "custom server access URL" (the tunnel fallback): zulupapa.org -> jpc.onl
    P="$A/plex/Library/Application Support/Plex Media Server/Preferences.xml"
    edit "$P" sed 's|customConnections="https://plex\.zulupapa\.org:443"|customConnections="https://plex.jpc.onl:443"|'
    grep -o 'customConnections="[^"]*"' "$P"
    echo "left over (should be empty except history/backups):"
    grep -rIl --exclude-dir={cache,logs,log,Logs,backups,temp,db} -e '192\.168\.1\.5[:" ]' \
      $A/tautulli $A/kometa $A/seerr $A/libreseerr $A/threadfin 2>/dev/null || true
  '';

  displayNames = {
    sabnzbd = "SABnzbd"; sonarr = "Sonarr"; radarr = "Radarr"; lidarr = "Lidarr";
    prowlarr = "Prowlarr"; bazarr = "Bazarr"; lazylibrarian = "LazyLibrarian";
    byparr = "Byparr"; ytdl = "YouTube-DL"; shelfmark = "Shelfmark";
  };
  # (karma's qBittorrent AutoRun route-epub.sh - e-books out of mixed
  # LazyLibrarian downloads into CWA's ingest - dropped 2026-12-08:
  # LazyLibrarian imports both the e-book and the audiobook itself)
in
{
  # ── storage (move day) ──────────────────────────────────────────────
  age.secrets.plex-auto-languages.file = ../../secrets/plex-auto-languages.age;
  age.secrets.fr24feed.file = ../../secrets/fr24feed.age;   # FR24FEED_FR24KEY=<key>
  # Shelfmark's download-side credentials, env file: PROWLARR_API_KEY, SABNZBD_API_KEY,
  # QBITTORRENT_USERNAME, QBITTORRENT_PASSWORD (the same values as Homepage's widgets),
  # HARDCOVER_API_KEY (the Hardcover token LazyLibrarian uses)
  age.secrets.shelfmark-env.file = ../../secrets/shelfmark-env.age;
  systemd.tmpfiles.rules = [ "d ${appdata}/shelfmark 0755 media users -" ];

  # the RTL-SDR stick (ADS-B receiver for the FR24 feed - sold as a DVB-T
  # stick, not used for TV): kernel DVB drivers off, /dev/rtl_sdr as on karma
  hardware.rtl-sdr.enable = true;
  services.udev.extraRules = ''
    SUBSYSTEM=="usb", ATTRS{idVendor}=="0bda", ATTRS{idProduct}=="2838", SYMLINK+="rtl_sdr", MODE="0660", GROUP="plugdev"
  '';

  # Seerr, Kometa, LibreSeerr (Podman's default network 10.88.0.0/16)
  # reach the arrs inside the VPN namespace through its port mappings
  myServices.vpnTorrent.allowedIngress = [ "192.168.1.0/24" "100.64.0.0/10" "10.88.0.0/16" ];

  boot.zfs.extraPools = lib.mkIf arrayInstalled disks;   # each mounts at /mnt/diskN (its own mountpoint)
  system.fsPackages = [ pkgs.mergerfs ];
  environment.systemPackages = [ pkgs.mergerfs pkgs.mergerfs-tools karmaFixup ];   # move day: sudo karma-fixup
  fileSystems."/mnt/user" = lib.mkIf arrayInstalled {
    device = lib.concatMapStringsSep ":" (d: "/mnt/${d}") disks;
    fsType = "fuse.mergerfs";
    options = [
      "allow_other" "use_ino" "cache.files=off" "dropcacheonclose=true"
      "category.create=epmfs"     # new files where their folder exists (keeps hardlinks possible)
      "moveonenospc=true" "minfreespace=100G" "fsname=mergerfs"
      "noforget" "inodecalc=path-hash"   # stable inodes for NFS clients (no "stale file handle")
      "x-systemd.requires=zfs-mount.service" "x-systemd.after=zfs-mount.service" "nofail"
    ];
  };

  # ── NFS for kuro, krugerrand, kimi, kepler (modules/shares/nfs, its
  # `server` flips to "kraken" on move day). Same options as karma's
  # Unraid exports; Paperless's originals read-only, read as its user.
  # torrents = finished downloads on the scratch SSD (ZFS: own fsid).
  # fsid on the mergerfs paths (a FUSE filesystem has no stable one).
  services.nfs.server = lib.mkIf arrayInstalled {
    enable = true;
    exports = let
      nets = [ "192.168.1.0/24" "100.64.0.0/10" ];
      rw = id: lib.concatMapStringsSep " " (n: "${n}(rw,async,no_subtree_check,no_root_squash,insecure${lib.optionalString (id != null) ",fsid=${toString id}"})") nets;
      ro-as = uid: lib.concatMapStringsSep " " (n: "${n}(ro,async,no_subtree_check,all_squash,anonuid=${toString uid},anongid=${toString uid},insecure)") nets;
      # zp's personal shares: every client (and client root) writes as
      # kraken's zp:users. zp is uid 1000 on kuro/krugerrand but 1002 here,
      # so files created over NFS were owned by "1000" (or root, via sudo)
      # and looked locked from the other side (2026-12-14).
      rw-zp = lib.concatMapStringsSep " " (n: "${n}(rw,async,no_subtree_check,all_squash,anonuid=${toString config.users.users.zp.uid},anongid=${toString config.users.groups.users.gid},insecure)") nets;
    in ''
      /srv/backup                                  ${rw-zp}
      /srv/home                                    ${rw-zp}
      /srv/trading                                 ${rw-zp}
      ${media}/media                    ${rw 101}
      /mnt/scratch/torrents/complete               ${rw null}
      /var/lib/paperless/media/documents/originals ${ro-as config.users.users.paperless.uid}
    '';
  };
  networking.firewall.interfaces.enp4s0 = lib.mkIf arrayInstalled {
    allowedTCPPorts = [ 2049 32400 8030 5055 ];   # NFSv4; Plex (host network - on karma Docker opened it); Tautulli, Seerr (native)
    allowedUDPPorts = [ 32410 32412 32413 32414 ];   # Plex GDM: LAN clients find the server by themselves
  };                                           # (tailscale0 is trusted anyway)
  # The apps on Podman's network (Tautulli, Seerr, Kometa) reach Plex at
  # 192.168.1.10:32400, but their traffic arrives over podman0, not enp4s0 -
  # without this it timed out (2026-11-27). Plex only, nothing else.
  networking.firewall.interfaces."podman*".allowedTCPPorts = lib.mkIf arrayInstalled [ 32400 8030 ];   # + Tautulli for Kometa

  # ── qBittorrent (native, already in the namespace): karma's port + paths
  myServices.vpnTorrent.webuiPort = 8181;                # the arrs expect localhost:8181
  # The NixOS module rewrites qBittorrent.conf from serverConfig at every
  # start, so settings changed in the web UI don't survive a restart - they
  # live here. Taken from karma's qBittorrent.conf (2026-11-27), seeding per
  # myServices.vpnTorrent.seedDays (7 days, then stop; the arrs delete).
  services.qbittorrent = lib.mkIf arrayInstalled {
    user = "media";
    group = "users";
    serverConfig = {
      BitTorrent = {
        MergeTrackersEnabled = true;               # same torrent added twice -> trackers merged
        Session = {
          # downloads on the scratch SSD (hosts/kraken/array.nix)
          DefaultSavePath = "/scratch/torrents/complete";
          TempPath = "/scratch/torrents/incomplete";
          TempPathEnabled = true;
          # automatic torrent management, as on karma: a category ("radarr",
          # "sonarr", ...) saves to <DefaultSavePath>/<category>
          DisableAutoTMMByDefault = lib.mkForce false;
          # queue and connections (karma's values)
          QueueingSystemEnabled = true;
          MaxActiveDownloads = 10;
          MaxActiveUploads = 4;
          MaxActiveTorrents = 40;
          IgnoreSlowTorrentsForQueueing = true;    # stalled torrents don't block the queue
          SlowTorrentsDownloadRate = 20;           # KiB/s
          SlowTorrentsUploadRate = 20;
          MaxConnections = 400;
          MaxConnectionsPerTorrent = 100;
          MaxUploads = 10;
          # never download files that are malware in fake releases
          ExcludedFileNamesEnabled = true;
          ExcludedFileNames = "*.exe, *.lnk, *.scr, *.bat, *.cmd, *.com, *.pif, *.vbs, *.msi, *.zipx";
        };
      };
      Application.MemoryWorkingSetLimit = 1024;    # MiB (default 512)
      Network.PortForwardingEnabled = false;       # no UPnP/NAT-PMP: the port is forwarded at AirVPN
      Preferences = {
        General.Locale = "en";
        Connection.ResolvePeerCountries = true;
        # No login for the arrs: they all reach qBittorrent as localhost
        # inside the namespace. Without this, one app with a wrong/empty
        # password (Lidarr) got localhost banned for everyone (403 in
        # Sonarr, 2026-11-27). Also LAN + tailnet without login, like karma.
        WebUI = {
          LocalHostAuth = false;
          AuthSubnetWhitelistEnabled = true;
          AuthSubnetWhitelist = "192.168.1.0/24, 100.64.0.0/10";
        };
      };
    };
  };

  # squid (home-proxy, host network, 192.168.15.5:3128) for Byparr: the
  # namespace's kill switch drops every new connection over the bridge
  # that isn't in allowedEgress - so exactly squid's address, nothing
  # else on the host or LAN (2026-11-27). The port is open on the bridge only.
  vpnNamespaces.airvpn.allowedEgress = [ "192.168.15.5" ];
  networking.firewall.interfaces.airvpn-br.allowedTCPPorts = [ 3128 13378 ];   # squid; abs-airvpn-proxy (below)
  services.squid = {
    enable = true;
    configText = squidConfText;
  };

  # Audiobookshelf for Shelfmark's library check (2026-12-22): ABS listens on
  # 127.0.0.1 only, the namespace can't reach that, so a socket proxy on the
  # bridge's host side (already in allowedEgress) forwards to it. Bridge port
  # only; ABS still needs its own token. FreeBind: the bridge may come up later.
  systemd.sockets.abs-airvpn-proxy = {
    description = "Audiobookshelf on the airvpn bridge (for Shelfmark)";
    wantedBy = [ "sockets.target" ];
    listenStreams = [ "192.168.15.5:13378" ];
    socketConfig.FreeBind = true;
  };
  # (its service: abs-airvpn-proxy in systemd.services below)

  # LAN access to the namespace's web UIs
  vpnNamespaces.airvpn.portMappings = lib.mapAttrsToList (_: p: { from = p; to = p; protocol = "tcp"; }) vpnPorts;

  # ── containers ──────────────────────────────────────────────────────
  virtualisation.oci-containers.containers = {
    # plex: native since 2026-11-29 (hosts/kraken/native-arrs.nix)

    # sets each show's audio/subtitle language from what you watch; no
    # config file - all env, the Plex token from agenix
    # (PLEX_TOKEN=<token>, secrets/plex-auto-languages.age)
    plex-auto-languages = {
      image = "docker.io/journeyover/plex-auto-languages:latest"; pull = "newer";
      autoStart = arrayInstalled;
      environment = {
        PLEX_URL = "http://127.0.0.1:32400";             # host network, same box as Plex
        TRIGGER_ON_PLAY = "true"; TRIGGER_ON_SCAN = "true"; TRIGGER_ON_ACTIVITY = "false";
        REFRESH_LIBRARY_ON_SCAN = "true";
        SCHEDULER_ENABLE = "true"; SCHEDULER_SCHEDULE_TIME = "02:00";
        IGNORE_LABELS = "PAL_IGNORE"; DEBUG = "false"; TZ = config.time.timeZone;
      };
      environmentFiles = [ config.age.secrets.plex-auto-languages.path ];
      volumes = [ "${appdata}/plex-auto-languages:/config" ];
      extraOptions = [ "--network=host" ];
    };

    # ── the rest, on Podman's default network (same host ports as karma) ──
    # tautulli: native since 2026-11-29 (hosts/kraken/native-arrs.nix)
    kometa = {
      image = "docker.io/kometateam/kometa:latest"; pull = "newer";
      autoStart = arrayInstalled;
      environment = { KOMETA_TIME = "03:00"; LOW_PRIORITY = "True"; TZ = config.time.timeZone; };
      # (its Plex token is in its own config.yml, copied with the appdata)
      volumes = [ "${appdata}/kometa:/config" ];
    };
    # seerr: native since 2026-11-29 (hosts/kraken/native-arrs.nix)
    calibre-web-automated = {
      image = "docker.io/crocodilestick/calibre-web-automated:latest"; pull = "newer";
      autoStart = arrayInstalled;
      environment = lsio;
      volumes = [ "${appdata}/calibre-web-automated:/config" "${media}/media/books:/calibre-library"
                  "/mnt/scratch/books-ingest:/cwa-book-ingest" ];   # ingest on the SSD: no array spin-up per import
      ports = [ "12020:8083" ];
    };
    # audiobookshelf: native since 2026-11-29 (hosts/kraken/native-arrs.nix)
    libreseerr = {
      image = "ghcr.io/zamnzim/libreseerr:latest"; pull = "newer";
      autoStart = arrayInstalled;
      environment = lsio;
      volumes = [ "${appdata}/libreseerr:/app/data" ];
      ports = [ "12030:5000" ];
    };
    threadfin = {
      image = "docker.io/fyb3roptik/threadfin:latest"; pull = "newer";
      autoStart = arrayInstalled;
      environment = { PUID = "1001"; TZ = "Europe/London"; };          # as on karma
      volumes = [ "${appdata}/threadfin/config:/home/threadfin/conf" "${appdata}/threadfin/temp:/tmp/threadfin" ];
      ports = [ "8050:34400" ];
      extraOptions = [ "--device=nvidia.com/gpu=all" ];
    };
    epg = {
      image = "ghcr.io/iptv-org/epg:master"; pull = "newer";   # this image has no "latest" tag
      autoStart = arrayInstalled;
      environment = { RUN_AT_STARTUP = "true"; TZ = config.time.timeZone; };
      volumes = [ "${appdata}/epg:/epg/public" ];
      ports = [ "8060:3000" ];
    };
    fr24feed = {
      image = "docker.io/thomx/fr24feed-piaware:latest"; pull = "newer";
      autoStart = arrayInstalled;
      environment = {
        SERVICE_ENABLE_FR24FEED = "true"; SERVICE_ENABLE_DUMP1090 = "true"; SERVICE_ENABLE_HTTP = "true";
        SERVICE_ENABLE_PIAWARE = "false"; SERVICE_ENABLE_ADSBEXCHANGE = "false"; SERVICE_ENABLE_OPENSKY = "false";
        SERVICE_ENABLE_ADSBHUB = "false"; SERVICE_ENABLE_ADSBFI = "false"; SERVICE_ENABLE_PLANEFINDER = "false";
        FR24FEED_RECEIVER = "avr-tcp"; FR24FEED_HOST = "127.0.0.1:30002"; FR24FEED_BS = "no"; FR24FEED_RAW = "no";
        FR24FEED_MLAT = "no"; FR24FEED_MLAT_DASH_WITHOUT_DASH_GPS = "no"; FR24FEED_LOGMODE = "1";
        TZ = config.time.timeZone;
      };
      environmentFiles = [ config.age.secrets.fr24feed.path ];         # FR24FEED_FR24KEY
      volumes = [
        "${appdata}/fr24feed-piaware/fr24feed.ini:/etc/fr24feed.ini"
        "${appdata}/fr24feed-piaware/piaware.conf:/etc/piaware.conf"
      ];
      ports = [ "11010:8080" "8754:8754" ];
      extraOptions = [ "--device=/dev/rtl_sdr" ];                       # the RTL-SDR stick (udev symlink above)
    };
    # home-proxy (squid): native since 2026-11-29 (services.squid above)

    # sabnzbd: native once secrets/sabnzbd-secrets.age exists (native-arrs.nix)
  } // lib.optionalAttrs (!sabnzbdNative) {
    sabnzbd = inVpn {
      image = "lscr.io/linuxserver/sabnzbd:latest"; pull = "newer";
      environment = lsio;
      volumes = [ "${appdata}/sabnzbd:/config" "/mnt/scratch/usenet:/data/usenet" ];   # usenet on the scratch SSD
    };
  } // {
    # prowlarr: native since 2026-12-12 (native-arrs.nix)
    byparr = let c = inVpn {
      image = "ghcr.io/thephaseless/byparr:latest"; pull = "newer";
      # squid home-proxy (1337x via the home IP), now home-proxy below,
      # reached on the VPN bridge's host side
      environment = { PORT = "8191"; HOST = "0.0.0.0"; BROWSER_LOCALE = "en-US"; TZ = config.time.timeZone;
                      PROXY_SERVER = "http://192.168.15.5:3128"; };
    };
    # max 1.5 cores: each 1337x challenge spiked all cores for a few seconds
    # and the CPU fan ramped up (~every 10 min); capped, a solve just takes
    # a bit longer. (--cpus, not CPUQuota: the container has its own cgroup)
    in c // { extraOptions = c.extraOptions ++ [ "--cpus=1.5" ]; };
    # sonarr: native since 2026-12-01 (nixpkgs v5 pre-release, hosts/kraken/native-arrs.nix);
    #   the v4 container pin was sha256:339814bbf50599ac3b59077c252f29833d0138b59a062d0e82ce37bdc7f04f86,
    #   its v4 database = rpool/safe/appdata@pre-sonarr-v5
    # radarr, lidarr: native since 2026-11-29 (hosts/kraken/native-arrs.nix)
    # bazarr: native since 2026-11-29 (hosts/kraken/native-arrs.nix)
    # Shelfmark (2026-12-22): book + audiobook search/requests, replacing LibreSeerr.
    # Full image (bundled Chrome = built-in Cloudflare bypass, for Direct Download
    # from Anna's Archive & co.; mirror URLs are added in the UI, Mirrors tab).
    # Searches through Prowlarr (books-tagged indexers + AudioBook Bay) and hands
    # releases to qBittorrent/SABnzbd on localhost, like the arrs; then e-books ->
    # CWA's ingest, audiobooks -> the Audiobookshelf library in the books-layout
    # shape (Author/{Series/}{Book N - }Title).
    # Chrome sandbox off (the default; needs a custom seccomp profile, untested on Podman).
    # Login: local accounts (AUTH_METHOD = builtin below; users zp/sc live in /config/users.db).
    # LAN/tailnet only for now (port 8084).
    shelfmark = let c = inVpn {
      image = "ghcr.io/calibrain/shelfmark:latest"; pull = "newer";
      environment = lsio // {
        INGEST_DIR = "/books";                         # e-books -> CWA ingest
        FILE_ORGANIZATION = "rename";                  # ingest folder: no sub-folders
        HARDLINK_TORRENTS = "false";                   # never hardlink into an ingest folder
        DESTINATION_AUDIOBOOK = "/audiobooks";
        FILE_ORGANIZATION_AUDIOBOOK = "organize";
        TEMPLATE_AUDIOBOOK_ORGANIZE = "{FirstAuthor}/{Series/}{Book SeriesPosition - }{PrimaryTitle}/{PrimaryTitle}";
        HARDLINK_TORRENTS_AUDIOBOOK = "false";         # scratch SSD -> array: different filesystems
        PROWLARR_ENABLED = "true";
        PROWLARR_URL = "http://127.0.0.1:9696";
        PROWLARR_INDEXERS = "3,5,4,2";                 # Prowlarr IDs (not names): 1337x, AudioBook Bay, NZBFinder, The Pirate Bay = the books-tagged ones
        PROWLARR_TORRENT_CLIENT = "qbittorrent";
        QBITTORRENT_URL = "http://127.0.0.1:8181";
        QBITTORRENT_CATEGORY = "shelfmark";            # -> /scratch/torrents/complete/shelfmark
        PROWLARR_USENET_CLIENT = "sabnzbd";
        SABNZBD_URL = "http://127.0.0.1:8080";
        SABNZBD_CATEGORY = "shelfmark";
        CALIBRE_WEB_URL = "http://192.168.1.10:12020";
        AUDIOBOOK_LIBRARY_URL = "https://audiobooks.jpc.onl";
        BOOK_LANGUAGE = "en,pt";
        AUTH_METHOD = "builtin";                       # local accounts (zp admin, sc user; created in the UI)
        # "already in your library" badges (read-only; docs/library-check.md)
        LIBRARY_CHECK_CALIBRE_ENABLED = "true";        # CWA's metadata.db, mounted :ro below
        CALIBRE_LIBRARY_DB_PATH = "/calibre-library/metadata.db";
        LIBRARY_CHECK_AUDIOBOOKSHELF_ENABLED = "true";
        AUDIOBOOKSHELF_URL = "http://192.168.15.5:13378/audiobookshelf";   # abs-airvpn-proxy; router base /audiobookshelf
        # AUDIOBOOKSHELF_TOKEN: ABS API key, pasted in Shelfmark's UI (Settings -> General)
        # Universal = metadata search, releases from every source (Prowlarr + Direct
        # Download); Direct mode would search the shadow libraries only.
        SEARCH_MODE = "universal";
        DIRECT_DOWNLOAD_ENABLED = "true";              # shadow libraries as an extra e-book source (mirrors in the UI);
                                                       # OceanofPDF searches on its own once it has a mirror (needs the bypass)
        LIBGEN_SEARCH_ENABLED = "true";                # LibGen searched directly (Anna's Archive down since 12-22), its mirrors in the UI
        USE_CF_BYPASS = "true";
        # Byparr (same namespace) solves via squid = the home IP: Cloudflare beat the bundled
        # Chrome from the VPN IP (OceanofPDF, 12-22). Searches use Byparr's fetched page; downloads
        # replay its cookies from the VPN IP, which Cloudflare may refuse (cf_clearance is per IP).
        USING_EXTERNAL_BYPASSER = "true";
        EXT_BYPASSER_URL = "http://127.0.0.1:8191";
        EXT_BYPASSER_TIMEOUT = "120000";               # Byparr is capped at 1.5 cores, solves take longer
        METADATA_PROVIDER = "hardcover";               # series + position feed the audiobook folders
        HARDCOVER_ENABLED = "true";                    # HARDCOVER_API_KEY (same token as LazyLibrarian's) in the env file
      };
      environmentFiles = [ config.age.secrets.shelfmark-env.path ];
      volumes = [ "${appdata}/shelfmark:/config"
                  "/mnt/scratch/books-ingest:/books"
                  "${media}/media/audiobooks:/audiobooks"
                  "${media}/media/books:/calibre-library:ro"   # folder, not the file: -wal/-shm must be visible
                  # the download clients' own paths, 1:1 (qBittorrent /scratch, SABnzbd /data/usenet)
                  "/mnt/scratch:/scratch" "/mnt/scratch/usenet:/data/usenet" ];
    };
    # Chrome crashes tabs with Podman's 64 MB /dev/shm; cap the CPU like Byparr
    # (Cloudflare solves spike every core and ramp the fan)
    in c // { extraOptions = c.extraOptions ++ [ "--shm-size=1g" "--cpus=1.5" ]; };
    lazylibrarian = inVpn {
      image = "lscr.io/linuxserver/lazylibrarian:latest"; pull = "newer";
      environment = lsio;
      volumes = [ "${appdata}/lazylibrarian:/config" "${media}/media/audiobooks:/audiobooks"
                  "/mnt/scratch/books-ingest:/ebook-ingest"   # e-books -> CWA's ingest
                  # CWA's Calibre library, read-only: only so a library scan
                  # (forceLibraryScan dir=/calibre) can mark owned e-books Open;
                  # CWA alone writes there
                  "${media}/media/books:/calibre:ro"
                  "/mnt/scratch/usenet:/data/usenet" "/mnt/scratch:/scratch" ];
    };
    ytdl = inVpn {
      image = "docker.io/voc0der/ytdl-material:latest"; pull = "newer";
      environment = { ytdl_use_local_db = "true"; write_ytdl_config = "true"; UID = "1000"; GID = "1000"; TZ = config.time.timeZone; };
      volumes = [ "${appdata}/youtubedl-material:/app/appdata" "${media}/youtube-dl/audio:/app/audio"
                  "${media}/youtube-dl/subscriptions:/app/subscriptions" "${media}/youtube-dl/video:/app/video" ];
    };
  };

  # Homepage tiles - only with the array in, so nothing shows red before
  # move day. (The VPN UIs are monitored on the namespace address; kraken
  # can't reach its own port mappings via its LAN IP.)
  services.homepage-dashboard = lib.mkIf arrayInstalled {
    services = lib.mkAfter [
      { Library = [
          { Plex = {
              href = "http://192.168.1.10:32400/web"; icon = "plex.png";
              description = "Movies, TV, music (GPU transcoding)";
              siteMonitor = "http://127.0.0.1:32400/identity";
          }; }
          { Audiobookshelf = {
              href = "https://audiobooks.jpc.onl"; icon = "audiobookshelf.png";
              description = "Audiobooks, podcasts, Blinkist (via the tunnel)";
              siteMonitor = "http://127.0.0.1:13378/healthcheck";
          }; }
          { Tautulli = {
              href = "http://192.168.1.10:8030"; icon = "tautulli.svg";
              description = "Plex stats"; siteMonitor = "http://127.0.0.1:8030";
          }; }
          { Seerr = {
              href = "https://seerr.jpc.onl"; icon = "seerr.svg";
              description = "Plex media requests (behind Cloudflare Access)"; siteMonitor = "http://127.0.0.1:5055";
          }; }
          { LibreSeerr = {
              href = "https://libreseerr.jpc.onl"; icon = "https://raw.githubusercontent.com/zamnzim/Libreseerr/main/branding/LibreseerrLogo.png";
              description = "Book/audiobook requests for LazyLibrarian (behind Cloudflare Access)"; siteMonitor = "http://127.0.0.1:12030";
          }; }
          { Shelfmark = {
              href = "http://192.168.1.10:8084"; icon = "mdi-book-search";
              description = "Book + audiobook search/requests (Prowlarr, Anna's Archive)";
              siteMonitor = "http://192.168.15.1:8084/api/health";
              # /api/stats with Shelfmark's read-only key (counts only, can't do
              # anything else); same value in shelfmark-env + homepage-env
              widget = {
                type = "customapi";
                url = "http://192.168.15.1:8084/api/stats";
                headers."X-Api-Key" = "{{HOMEPAGE_VAR_SHELFMARK_KEY}}";
                refreshInterval = 60000;
                mappings = [
                  { field.queue = "active";      label = "Downloading"; }
                  { field.queue = "queued";      label = "Queued"; }
                  { field.requests = "pending";  label = "Requests"; }
                  { field.added = "total_7d";    label = "Added (7d)"; }
                ];
              };
          }; }
          { "Calibre-Web" = {
              href = "http://192.168.1.10:12020"; icon = "calibre-web.svg";
              description = "E-books (Calibre-Web-Automated)"; siteMonitor = "http://127.0.0.1:12020";
          }; }
        ];
      }
      { Extras = [
          { Threadfin = {
              href = "http://192.168.1.10:8050/web/"; icon = "threadfin.svg";
              description = "IPTV/EPG proxy for Plex DVR"; siteMonitor = "http://127.0.0.1:8050/web/";
          }; }
          { EPG = {
              href = "http://192.168.1.10:8060/guide.xml"; icon = "threadfin.svg";
              description = "MEO Portugal EPG grabber, feeds Threadfin"; siteMonitor = "http://127.0.0.1:8060/";
          }; }
          { FR24 = {
              href = "http://192.168.1.10:11010"; icon = "flightradar24.svg";
              description = "ADS-B feeder (SkyAware map; status :8754)"; siteMonitor = "http://127.0.0.1:11010";
          }; }
        ];
      }
      { Arrs = lib.mapAttrsToList (name: port: {
          ${displayNames.${name}} = {
            href = "http://192.168.1.10:${toString port}";
            icon = if name == "ytdl" then "ytdl-material.png" else "${name}.png";
            siteMonitor = "http://192.168.15.1:${toString port}";
          } // lib.optionalAttrs (!lib.elem name [ "ytdl" "lazylibrarian" ]) {   # no Homepage widget for these
            # API key from secrets/homepage-env.age (HOMEPAGE_VAR_<APP>_KEY);
            # on the namespace address like siteMonitor
            widget = {
              type = name;
              url = "http://192.168.15.1:${toString port}";
              key = "{{HOMEPAGE_VAR_${lib.toUpper name}_KEY}}";
            };
          };
        }) (removeAttrs vpnPorts [ "byparr" "shelfmark" ]);   # Shelfmark: Library section
      }
    ];
    settings.layout.Arrs = { style = "row"; columns = 4; };
    settings.layout.Library = { style = "row"; columns = 3; };
    settings.layout.Extras = { style = "row"; columns = 3; };
  };

  systemd.services = lib.mkMerge [
    # squid binds the bridge's host address, which only exists with the namespace up
    { squid = { after = [ "airvpn.service" ]; requires = [ "airvpn.service" ]; wantedBy = [ "airvpn.service" ]; }; }
    { abs-airvpn-proxy = {
        description = "Audiobookshelf proxy for the airvpn namespace";
        serviceConfig = {
          ExecStart = "${config.systemd.package}/lib/systemd/systemd-socket-proxyd --exit-idle-time=10min 127.0.0.1:13378";
          PrivateTmp = true;
          DynamicUser = true;
        };
    }; }
    # every container: never start on a missing appdata / array mount
    (lib.genAttrs (map (n: "podman-${n}") containerNames) (_: {
      unitConfig.RequiresMountsFor = [ appdata ] ++ lib.optionals arrayInstalled [ media "/mnt/scratch" ];
    }))
    # new token -> restart
    { podman-plex-auto-languages.restartTriggers = [ (builtins.hashFile "sha256" config.age.secrets.plex-auto-languages.file) ];
      podman-fr24feed.restartTriggers = [ (builtins.hashFile "sha256" config.age.secrets.fr24feed.file) ];
      podman-shelfmark.restartTriggers = [ (builtins.hashFile "sha256" config.age.secrets.shelfmark-env.file) ];
      podman-plex-auto-languages.after = [ "plex.service" ]; }
    # the VPN ones: only with the namespace up
    (lib.genAttrs (map (n: "podman-${n}") vpnContainers) (_: {
      after = [ "airvpn.service" ];
      requires = [ "airvpn.service" ];
    }))
    # qBittorrent: karma's container paths, as media:users
    (lib.mkIf arrayInstalled {
      nfs-server.unitConfig.RequiresMountsFor = [ "/mnt/user" "/mnt/scratch" "/srv/home" "/srv/backup" "/srv/trading" ];
      qbittorrent = {
        unitConfig.RequiresMountsFor = [ media "/mnt/scratch" ];
        serviceConfig.BindPaths = [
          "/mnt/scratch:/scratch"                        # downloads (same path in the arrs - no mapping needed; karma's /torrents dropped 2026-12)
        ];
        serviceConfig.UMask = lib.mkForce "0022";
      };
    })
    # LazyLibrarian drops a .opf + cover .jpg next to every e-book it hands to
    # CWA's ingest; CWA takes only the book and leaves those behind. Sweep
    # them (and the empty Author/Title folders) once they're 30+ min old.
    (lib.mkIf arrayInstalled {
      books-ingest-cleanup = {
        description = "Remove LazyLibrarian leftovers (.opf/.jpg) from CWA's ingest folder";
        unitConfig.RequiresMountsFor = [ "/mnt/scratch" ];
        serviceConfig = { Type = "oneshot"; User = "media"; Group = "users"; };
        script = ''
          d=/mnt/scratch/books-ingest
          ${pkgs.findutils}/bin/find "$d" -mindepth 2 -type f \( -name '*.opf' -o -name '*.jpg' \) -mmin +30 -delete
          ${pkgs.findutils}/bin/find "$d" -mindepth 1 -type d -empty -mmin +30 -delete
        '';
      };
    })
  ];

  systemd.timers.books-ingest-cleanup = lib.mkIf arrayInstalled {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = "hourly"; RandomizedDelaySec = "5m"; };
  };
}
