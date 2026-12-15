# ../../hosts/kraken/ups.nix
#
# NUT for the APC UPS on kraken's USB (051d:0002), 2026-12-15:
#   - upsd on localhost:3493 - Home Assistant's NUT integration reads it
#     (host network, no login needed for reading)
#   - upsmon shuts kraken down cleanly on a power cut. The UPS is a Back-UPS
#     ES 550G at ~74% load: a full battery lasts only ~127 s (measured
#     2026-12-15). The driver ignores the UPS's own LB flag and raises it at
#     < 100 s estimated runtime (or < 40% charge): on mains that's clear of
#     the 127 s, after a power cut it's reached in ~25-30 s on battery -
#     flickers ride through, kraken still gets ~100 s to shut down. As the
#     battery ages and full runtime drops under 100 s, any power cut means an
#     immediate shutdown (the safe failure; ups.status then shows "OL LB").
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
        "override.battery.runtime.low = 100"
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
