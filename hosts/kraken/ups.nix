# ../../hosts/kraken/ups.nix
#
# NUT for the APC UPS on kraken's USB (051d:0002), 2026-12-15:
#   - upsd on localhost:3493 - Home Assistant's NUT integration reads it
#     (host network, no login needed for reading)
#   - upsmon shuts kraken down cleanly on a power cut, before the UPS runs
#     dry. Earlier than the UPS's own "low battery" (often ~10%): a NAS with
#     spinning disks, ZFS and running services wants margin, so the driver
#     ignores the UPS's LB flag and raises its own at < 40% charge or
#     < 5 min estimated runtime, whichever comes first.
# Check: `upsc apc@localhost` (battery.charge, battery.runtime, ups.status).
{ config, ... }:

{
  age.secrets.nut-upsmon.file = ../../secrets/nut-upsmon.age;

  power.ups = {
    enable = true;
    mode = "standalone";                 # this host only; upsd on localhost
    ups.apc = {
      driver = "usbhid-ups";
      port = "auto";
      description = "APC UPS (kraken)";
      directives = [
        "ignorelb"
        "override.battery.charge.low = 40"
        "override.battery.runtime.low = 300"
      ];
    };
    users.upsmon = {
      passwordFile = config.age.secrets.nut-upsmon.path;
      upsmon = "primary";
    };
    upsmon.monitor.apc = {
      user = "upsmon";
      type = "primary";
    };
  };
}
