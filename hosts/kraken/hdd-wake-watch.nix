# ../../hosts/kraken/hdd-wake-watch.nix
#
# Who wakes the HDDs? (2026-11-29) For the drives that are allowed to spin
# down (the array.nix hdparm rule: Exos ST16000NM001G + WD20EFRX):
#   hdd-power-watch  every 2 min hdparm -C (CHECK POWER MODE - doesn't wake
#                    or reset the standby timer); logs active <-> standby
#                    changes only. Shows whether -S 241 is honoured at all.
#   hdd-wake-watch   bpftrace: the first read/write a disk gets after >30 min
#                    without one (= it had spun down) is logged with the
#                    issuing task, plus every process that asked mergerfs
#                    (/mnt/user, FUSE) for something in the 2 minutes before.
#                    ZFS issues disk I/O from its own threads (z_rd_int...), so
#                    the FUSE callers are the useful part; "nfsd" = another
#                    host over NFS. Non-data commands (SMART, hdparm) skipped.
# Read with: journalctl -u hdd-wake-watch -u hdd-power-watch
# Cheap, but it's a diagnostic: drop the import once the answer is in.
{ pkgs, ... }:

let
  models = "ST16000NM001G|WD20EFRX";

  # dev_t inside the kernel = major << 20 | minor
  devFilter = pkgs.writeShellScript "hdd-devs" ''
    ${pkgs.util-linux}/bin/lsblk -d -n -o NAME,MAJ:MIN,MODEL,SERIAL \
      | ${pkgs.gnugrep}/bin/grep -E '${models}'
  '';

  wakeWatch = pkgs.writeShellScript "hdd-wake-watch" ''
    set -eu
    devs=$(${devFilter})
    echo "watching:"; echo "$devs"
    cond=$(echo "$devs" | while read -r _ mm _; do
      echo "args.dev == $(( (''${mm%:*} << 20) | ''${mm#*:} ))"
    done | paste -sd'|' | sed 's/|/ || /g')
    exec ${pkgs.bpftrace}/bin/bpftrace -e '
      kprobe:__fuse_simple_request { @fuse[comm] = (nsecs, pid); }

      tracepoint:block:block_rq_issue /('"$cond"') &&
        (args.rwbs[0] == 82 || args.rwbs[0] == 87 || (args.rwbs[0] == 70 && args.rwbs[1] == 87))/ {
        $last = @lastio[args.dev];
        if ($last == 0 || nsecs - $last > 1800000000000) {
          time("%F %T ");
          if ($last == 0) { printf("FIRST-IO "); } else { printf("WAKE "); }
          printf("dev %d:%d by %s (%s)\n", args.dev >> 20, args.dev & 0xfffff, comm, args.rwbs);
          for ($kv : @fuse) {
            if (nsecs - $kv.1.0 < 120000000000) {
              printf("    /mnt/user caller: %s (pid %d), %d s before\n",
                     $kv.0, $kv.1.1, (nsecs - $kv.1.0) / 1000000000);
            }
          }
        }
        @lastio[args.dev] = nsecs;
      }

      END { clear(@fuse); clear(@lastio); }'
  '';

  powerWatch = pkgs.writeShellScript "hdd-power-watch" ''
    set -u
    declare -A state
    while :; do
      while read -r name mm _ serial; do
        s=$(${pkgs.hdparm}/bin/hdparm -C /dev/$name 2>/dev/null | ${pkgs.gnused}/bin/sed -n 's/.*drive state is: *//p')
        if [ "''${state[$name]:-}" != "$s" ]; then
          echo "$name ($mm, $serial): ''${state[$name]:-start} -> $s"
          state[$name]=$s
        fi
      done < <(${devFilter})
      sleep 120
    done
  '';
in
{
  systemd.services.hdd-wake-watch = {
    description = "Log what wakes the spun-down HDDs";
    after = [ "local-fs.target" ];
    wantedBy = [ "multi-user.target" ];
    path = [ pkgs.coreutils pkgs.gnused ];
    serviceConfig = { ExecStart = wakeWatch; Restart = "on-failure"; RestartSec = 30; };
  };
  systemd.services.hdd-power-watch = {
    description = "Log HDD active/standby changes";
    after = [ "local-fs.target" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = { ExecStart = powerWatch; Restart = "on-failure"; RestartSec = 30; };
  };
}
