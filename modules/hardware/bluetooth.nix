# ../../modules/hardware/bluetooth.nix
{ config, lib, ... }:

let
  cfg = config.myHardware.bluetooth;
in
{
  options.myHardware.bluetooth = {
    enable = lib.mkEnableOption "Bluetooth support";

    # Class of Device major/minor bits (the service bits are added by BlueZ).
    # BlueZ derives them from the hostnamectl chassis, but only knows laptop/
    # desktop/server/handset/tablet/watch: a "convertible" (kuro)
    # advertises "Miscellaneous" (0x6c0000), and a car head unit paired and
    # then dropped the link during service discovery. "0x00010c" = Computer/Laptop.
    class = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = "0x00010c";
      description = "Bluetooth Class of Device for main.conf (null = BlueZ default).";
    };
  };

  config = lib.mkIf cfg.enable {
    hardware.bluetooth = {
      enable = true;
      powerOnBoot = true;
      settings.General = lib.mkIf (cfg.class != null) { Class = cfg.class; };
    };
  };
}
