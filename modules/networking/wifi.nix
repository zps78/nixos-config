# modules/networking/wifi.nix
#
# WiFi capability module
#
# Purpose:
# - Enables modern WiFi backend (iwd)
# - Points NetworkManager at that backend
# - Optionally unloads the WiFi driver around sleep (unloadOnSleep)
#
# This module does NOT:
# - enable NetworkManager
# - configure DNS
# - configure firewall
# - define system networking profile
#

{ config, lib, pkgs, ... }:

let
  cfg = config.myNetwork.wifi;
in
{
  options.myNetwork.wifi = {
    enable = lib.mkEnableOption "Wifi iwd backend activation";

    unloadOnSleep = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = "ath11k_pci";
      description = ''
        Kernel module of a WiFi card that fails to resume: unloaded before
        suspend/hibernate, loaded again on wake, so the card is never asked
        to resume (it starts fresh instead). null = leave the driver alone.
      '';
    };
  };

  config = lib.mkIf cfg.enable (lib.mkMerge [
    {
      ############################################################
      # NetworkManager WiFi backend
      ############################################################
      #
      # Uses iwd instead of wpa_supplicant: faster, simpler, more modern.
      # NetworkManager owns the connection profiles and autoconnect; iwd
      # just handles authentication and the radio.
      #

      networking.networkmanager.wifi.backend = "iwd";
      networking.wireless.iwd.enable = true;
    }

    ############################################################
    # Driver out around sleep
    ############################################################
    #
    # kepler (X13 Gen 3, Qualcomm WCN6855 / ath11k_pci), 2026-12-29: on a
    # resume the card's firmware didn't answer ("failed to resume core:
    # -110"), and from then on it hung in every boot ("MHI did not enter
    # READY state") - same on older generations - until a long power-off.
    # A unit pulled in by sleep.target: starting it (before sleeping) removes
    # the module, stopping it (on wake: StopWhenUnneeded once sleep.target is
    # gone) loads it again. Costs ~2 s before WiFi reconnects after a wake.
    (lib.mkIf (cfg.unloadOnSleep != null) {
      systemd.services.wifi-unload-on-sleep = {
        description = "Unload the WiFi driver (${cfg.unloadOnSleep}) for sleep, load it on wake";
        before = [ "sleep.target" ];
        wantedBy = [ "sleep.target" ];
        unitConfig.StopWhenUnneeded = true;
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${pkgs.kmod}/bin/modprobe -r ${cfg.unloadOnSleep}";
          ExecStop = "${pkgs.kmod}/bin/modprobe ${cfg.unloadOnSleep}";
        };
      };
    })
  ]);
}
