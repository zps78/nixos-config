# ../../hosts/kimi/auto-off.nix
#
# kimi is the sim rig's appliance (SimHub for GT7 on the PS5): power it off
# once the PS5 has been off / in rest mode for 10 minutes. Woken again by WoL
# (kraken's wol-web) or the power button.
#
# PS5 state: the PlayStation discovery protocol (what Remote Play uses) -
# "SRCH" to UDP 9302 answers "HTTP/1.1 200 Ok" when on, "620 Server Standby"
# in rest mode, nothing when fully off. (Ping doesn't help: the PS5 answers
# it in rest mode too.)
#
# Never while a Moonlight stream is open or someone is logged in over SSH.
# Booted without the PS5 ever coming on (e.g. just to change SimHub
# settings): 1 hour from boot instead of 10 minutes.
{ pkgs, lib, ... }:

let
  ps5 = "192.168.1.5";
  idleMinutes = 10;
  bootGraceMinutes = 60;
  state = "/run/kimi-auto-off";

  check = pkgs.writeShellScript "kimi-auto-off" ''
    set -u
    PATH=${lib.makeBinPath [ pkgs.socat pkgs.coreutils pkgs.gnugrep pkgs.procps pkgs.systemd pkgs.util-linux ]}
    mkdir -p ${state}
    now=$(date +%s)
    boot=$(( now - $(cut -d. -f1 /proc/uptime) ))
    # never seen on since boot: pretend it was last on (grace - idle) minutes after boot
    [ -f ${state}/last-on ] || echo $(( boot + (${toString bootGraceMinutes} - ${toString idleMinutes}) * 60 )) > ${state}/last-on

    reply=$(printf 'SRCH * HTTP/1.1\ndevice-discovery-protocol-version:00030010\n' \
      | socat -T2 - UDP4-DATAGRAM:${ps5}:9302 2>/dev/null | head -1)
    case "$reply" in
      *" 200 "*) echo "$now" > ${state}/last-on; echo on > ${state}/ps5; exit 0 ;;
      *" 620 "*) echo rest > ${state}/ps5 ;;
      *)         echo off > ${state}/ps5 ;;
    esac

    idle=$(( (now - $(cat ${state}/last-on)) / 60 ))
    [ "$idle" -ge ${toString idleMinutes} ] || exit 0

    # a Moonlight stream is open (Sunshine logs CONNECTED/DISCONNECTED)
    last=$(grep -hoE 'CLIENT (CONNECTED|DISCONNECTED)' /home/gt/.config/sunshine/sunshine.log 2>/dev/null | tail -1)
    if [ "$last" = "CLIENT CONNECTED" ]; then echo "PS5 $(cat ${state}/ps5) for $idle min, but a Moonlight stream is open"; exit 0; fi
    # someone is logged in over SSH
    if who | grep -q 'pts/'; then echo "PS5 $(cat ${state}/ps5) for $idle min, but an SSH session is open"; exit 0; fi

    echo "PS5 $(cat ${state}/ps5) for $idle min - powering off"
    systemctl poweroff
  '';
in
{
  systemd.services.kimi-auto-off = {
    description = "Power kimi off when the PS5 has been off/asleep for ${toString idleMinutes} min";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    serviceConfig = { Type = "oneshot"; ExecStart = check; };
  };
  systemd.timers.kimi-auto-off = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnBootSec = "2min"; OnUnitActiveSec = "1min"; AccuracySec = "10s"; };
  };
}
