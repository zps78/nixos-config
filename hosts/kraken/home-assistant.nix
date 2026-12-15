# ../../hosts/kraken/home-assistant.nix
#
# Home Assistant (2026-12-15): the official container, not the NixOS module -
# integrations (and HACS) are added from the web UI without declaring each
# one's Python dependencies here. Own file so it moves cleanly to karma at
# the NAS/PC split.
#
#   http://kraken:8123 - LAN (enp4s0) + Tailscale; no tunnel route
#   config: /srv/appdata/home-assistant (the UI's state; snapshotted with
#   the rest of appdata)
#
# Bluetooth (BLE sensors) through the host's BlueZ, per HA's container
# docs: /run/dbus mounted read-only, NET_ADMIN + NET_RAW, rootful container
# (Podman runs these as root). kraken's AX200 is on the motherboard that
# becomes the gaming PC at the split - an ESPHome Bluetooth proxy or a USB
# dongle would keep the sensors independent of the host.
#
# Updates: :stable with pull = "newer" -> containers-update.nix brings each
# monthly release within a week. Pin a version here to hold one.
{ config, ... }:

let
  dataDir = "/srv/appdata/home-assistant";
in
{
  virtualisation.oci-containers.containers.home-assistant = {
    image = "ghcr.io/home-assistant/home-assistant:stable";
    pull = "newer";
    autoStart = true;
    environment.TZ = config.time.timeZone;
    volumes = [
      "${dataDir}:/config"
      "/run/dbus:/run/dbus:ro"
    ];
    extraOptions = [
      "--network=host"
      "--cap-add=NET_ADMIN"
      "--cap-add=NET_RAW"
    ];
  };

  systemd.tmpfiles.rules = [ "d ${dataDir} 0755 root root -" ];
  systemd.services."${config.virtualisation.oci-containers.backend}-home-assistant".unitConfig.RequiresMountsFor = [ dataDir ];

  # BlueZ on the host (modules/hardware/bluetooth.nix: just hardware.bluetooth)
  # (myHardware.bluetooth.enable = true is set in configuration.nix)

  networking.firewall.interfaces.enp4s0.allowedTCPPorts = [ 8123 ];   # tailscale0 is trusted already

  myServices.alerts.failureUnits = [ "${config.virtualisation.oci-containers.backend}-home-assistant" ];
}
