# ../../hosts/kraken/array.nix
#
# The media array and its helpers (since the move from karma, 2026-11-27):
#
#   scratch   T500 500GB, pool "scratch" at /mnt/scratch - downloads in
#             progress and freshly finished (qBittorrent seeds them 7 days,
#             the arrs import by copy). No snapshots: temporary data.
#   parity    Exos 16TB ZL2MZHEP, XFS at /mnt/parity1 - SnapRAID parity for
#             the media datasets of disk1-5 (each disk is a single-disk ZFS
#             pool from Unraid; ZFS detects corruption, SnapRAID repairs it
#             and rebuilds a dead disk). One data entry per disk: only
#             /mnt/diskN/media-server (the only dataset left on disk1-5 since
#             2026-12-01; anything else added there isn't covered - a second entry on the same
#             disk would break the recovery maths).
#   scrubs    rpool/games/vault/scratch monthly (modules/storage), disk1-5
#             quarterly (user's decision 2026-11-25), each with a
#             healthchecks.io check and the ntfy summary.
#
# One-time setup (MOVE-DAY.md): the scratch pool and the parity filesystem
# are created by hand, then a first `snapraid sync` (long: ~33 TB).
{ config, lib, pkgs, ... }:

let
  disks = [ "disk1" "disk2" "disk3" "disk4" "disk5" ];
in
{
  # ── scratch ─────────────────────────────────────────────────────────
  myStorage.zfs.extraPools = [ "scratch" ];
  fileSystems."/mnt/scratch" = {
    device = "scratch";
    fsType = "zfs";
    options = [ "nofail" "x-systemd.requires=zfs-import-scratch.service" "x-systemd.after=zfs-import-scratch.service" ];
  };
  systemd.tmpfiles.rules = [ "d /var/lib/snapraid 0755 root root -" ]
    ++ map (d: "d /mnt/scratch/${d} 0775 media users -") [
      "torrents" "torrents/incomplete" "torrents/complete" "usenet"
      # Calibre-Web-Automated's ingest (= LazyLibrarian's e-book folder);
      # CWA imports into the library on the array and empties it
      "books-ingest"
      # HandBrakeCLI work area (myFeatures.media-tools): sources in watch/,
      # results in output/ - re-encodes on the SSD, not the array
      "handbrake" "handbrake/watch" "handbrake/output"
    ];

  # ── parity + SnapRAID ───────────────────────────────────────────────
  fileSystems."/mnt/parity1" = {
    device = "/dev/disk/by-id/ata-ST16000NM001G-2KK103_ZL2MZHEP-part1";
    fsType = "xfs";
    options = [ "nofail" "noatime" ];
  };

  services.snapraid = {
    enable = true;
    parityFiles = [ "/mnt/parity1/snapraid.parity" ];
    dataDisks = lib.listToAttrs (lib.imap1 (i: d: lib.nameValuePair "d${toString i}" "/mnt/${d}/media-server") disks);
    # content files: the system SSD + two data disks (outside the data paths)
    contentFiles = [ "/var/lib/snapraid/snapraid.content" "/mnt/disk1/snapraid.content" "/mnt/disk2/snapraid.content" ];
    # downloads and work folders change all the time and are re-downloadable
    # (they also made the first sync warn about files changing under it)
    exclude = [ "*.unrecoverable" "/lost+found/" ".Trash-*/" "*.!qB" "*.part" "/.zfs/"
                "/youtube-dl/"     # the ytdl container's live folder (karma's torrents, usenet, unmanic... gone 2026-12-02)
                # SQLite's live side files (Calibre's metadata.db in media/books):
                # the WAL shrinks to 0 bytes on checkpoint, and SnapRAID refuses
                # to sync a file that went to zero size (2026-12-11 failure).
                # The data is in the .db itself once checkpointed.
                "*.db-wal" "*.db-shm" "*.db-journal" ];
    sync.interval = "01:00";                                     # daily
    scrub = { interval = "Mon *-*-* 02:00:00"; plan = 8; olderThan = 10; };   # weekly, 8% of the oldest
  };
  # SnapRAID needs the disks and parity mounted - never run against bare
  # mountpoints (it would treat a missing disk as "all files deleted")
  systemd.services.snapraid-sync.unitConfig.RequiresMountsFor = [ "/mnt/parity1" ] ++ map (d: "/mnt/${d}/media-server") disks;
  systemd.services.snapraid-scrub.unitConfig.RequiresMountsFor = [ "/mnt/parity1" ] ++ map (d: "/mnt/${d}/media-server") disks;

  # ── scrubs: monthly for the rest, quarterly for the media disks ──────
  services.zfs.autoScrub.pools = [ "rpool" "games" "vault" "scratch" ];
  systemd.services.zfs-scrub-media = {
    description = "ZFS scrub of the media disks (quarterly)";
    serviceConfig.Type = "oneshot";
    path = [ config.boot.zfs.package ];
    script = "zpool scrub -w ${lib.concatStringsSep " " disks}";   # waits until all five are done
    onSuccess = [ "zfs-scrub-report.service" ];
  };
  systemd.timers.zfs-scrub-media = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = "*-01,04,07,10-15 03:30:00"; Persistent = true; RandomizedDelaySec = "1h"; };
  };

  # ── spin-down ───────────────────────────────────────────────────────
  # The media disks + parity (Exos 16TB) and the unused 2TB pair sleep
  # after 30 min idle (-S 241). vault's 4TB WD40EFRX mirrors stay spinning:
  # they hold the live /srv data. Anything polling SMART must skip drives in
  # standby (smartd -n standby in modules/services/alerts.nix, scrutiny's
  # metrics_smart_args) or it wakes them again.
  # The Exos only honour -S with their EPC feature set ON (-S then lands in
  # EPC's Standby Z timer). 4 of the 6 (firmware SN03) had EPC switched off
  # and never slept; re-enabled 2026-11-29 with
  #   openSeaChest_PowerControl -d /dev/sdX --EPCfeature enable
  # (stored in the drive). Check: --showEPCSettings -> Standby Z *18000.
  # A replacement Exos may need the same.
  services.udev.extraRules = ''
    ACTION=="add|change", SUBSYSTEM=="block", KERNEL=="sd[a-z]*", ENV{DEVTYPE}=="disk", ENV{ID_MODEL}=="ST16000NM001G*|WDC_WD20EFRX*", RUN+="${pkgs.hdparm}/bin/hdparm -S 241 /dev/%k"
    # the unused 2TB WD Reds ignore -S (never slept in 2 days of logging, 2026-11-30):
    # spin them down right away when they appear; nothing reads them (no pool)
    ACTION=="add", SUBSYSTEM=="block", KERNEL=="sd[a-z]*", ENV{DEVTYPE}=="disk", ENV{ID_MODEL}=="WDC_WD20EFRX*", RUN+="${pkgs.hdparm}/bin/hdparm -y /dev/%k"
  '';
  services.scrutiny.collector.settings.commands.metrics_smart_args = "--xall --json -n standby";

  # The drives' own -S timer turned out unreliable: on 2026-12-13 all six
  # Exos + the 2TB pair were spinning after 35+ min with zero I/O (and the
  # lifetime Start_Stop_Count of ~250 in 41k hours says they never slept on
  # karma either - Unraid spin-down was off there). So kraken does it itself,
  # like Unraid/hd-idle: once a minute compare each disk's completed-I/O
  # counter; unchanged for 30 min and not already in standby -> hdparm -y.
  # (hdparm -C / -y and smartctl are passthrough commands - they don't count
  # in /sys/block/*/stat, so the checks themselves don't reset the clock.)
  systemd.services.disk-spindown = {
    description = "Spin down idle array/parity disks (30 min without I/O)";
    serviceConfig.Type = "oneshot";
    script = ''
      PATH=${lib.makeBinPath [ pkgs.hdparm pkgs.coreutils pkgs.gawk pkgs.gnugrep ]}
      idle=$((30 * 60))
      st=/run/disk-spindown; mkdir -p $st
      now=$(date +%s)
      for dev in /dev/disk/by-id/ata-ST16000NM001G-* /dev/disk/by-id/ata-WDC_WD20EFRX-*; do
        case "$dev" in *-part*) continue ;; esac
        [ -e "$dev" ] || continue
        k=$(basename "$(readlink -f "$dev")")
        io=$(awk '{print $1 + $5}' /sys/block/$k/stat)
        last=""; since=$now
        [ -f $st/$k ] && read -r last since < $st/$k
        if [ "$io" != "$last" ]; then
          # gap log for comparing timer lengths (10/20/30 min): a disk busy
          # again after 5+ quiet minutes -> "sdX active after N min quiet"
          if [ -n "$last" ] && [ $(( (now - since) / 60 )) -ge 5 ]; then
            echo "$k active after $(( (now - since) / 60 )) min quiet"
          fi
          echo "$io $now" > $st/$k; continue
        fi
        [ $((now - since)) -ge $idle ] || continue
        hdparm -C "$dev" 2>/dev/null | grep -q standby && continue
        echo "$k ($(basename "$dev" | cut -c1-30)) idle $(( (now - since) / 60 )) min - spinning down"
        hdparm -y "$dev" >/dev/null
      done
    '';
  };
  systemd.timers.disk-spindown = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnBootSec = "5min"; OnUnitActiveSec = "1min"; AccuracySec = "10s"; };
  };

  # Storage tile on Homepage: one "Media array" line + its own scrub date
  myStorage.statusApi.arrayPools = disks;

  myServices.alerts.failureUnits = [ "snapraid-sync" "snapraid-scrub" "zfs-scrub-media" ];
  myServices.alerts.healthchecks.checks = {
    snapraid-sync = "kraken-snapraid-sync";      # daily
    snapraid-scrub = "kraken-snapraid-scrub";    # weekly
    zfs-scrub-media = "kraken-scrub-media";      # quarterly
  };

  environment.systemPackages = [ pkgs.xfsprogs pkgs.snapraid ];
}
