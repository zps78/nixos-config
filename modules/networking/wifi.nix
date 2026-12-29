# modules/networking/wifi.nix
#
# WiFi capability module
#
# Purpose:
# - Enables modern WiFi backend (iwd)
# - Points NetworkManager at that backend
# - Optionally unloads the WiFi driver around sleep (unloadOnSleep)
# - Optionally keeps an older Qualcomm WCN6855 firmware (wcn6855Firmware)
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

  # The WCN6855 files from one linux-firmware release, laid out as the package installs them:
  # the source has hw2.0 alone, hw2.1 is links (WHENCE "Link:" lines) - copied the same way
  wcn6855 = { version, hash }: let
    src = pkgs.fetchzip {
      url = "https://gitlab.com/api/v4/projects/kernel-firmware%2Flinux-firmware/repository/archive.tar.gz?sha=refs%2Ftags%2F${version}";
      inherit hash;
      extension = "tar.gz";
    };
  in pkgs.runCommand "wcn6855-firmware-${version}" { } ''
    d=$out/lib/firmware/ath11k/WCN6855
    mkdir -p $d
    cp -rL ${src}/ath11k/WCN6855/hw2.0 $d/
    mkdir -p $d/hw2.1/nfa765
    for f in regdb.bin board-2.bin amss.bin m3.bin; do cp $d/hw2.0/$f $d/hw2.1/; done
    for f in amss.bin m3.bin; do cp $d/hw2.0/nfa765/$f $d/hw2.1/nfa765/; done
  '';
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

    wcn6855Firmware = lib.mkOption {
      type = lib.types.nullOr (lib.types.submodule {
        options = {
          version = lib.mkOption { type = lib.types.str; description = "linux-firmware release tag, e.g. 20261124"; };
          hash = lib.mkOption { type = lib.types.str; description = "fetchzip hash of that release's source"; };
        };
      });
      default = null;
      description = ''
        Use the Qualcomm WCN6855 (ath11k) firmware files of this linux-firmware
        release instead of the current package's - for a firmware update that
        stops the card from starting. Only the WCN6855 directory; the rest of
        linux-firmware stays current. null = the package's own.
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
    ############################################################
    # Older WCN6855 firmware
    ############################################################
    #
    # kepler (QCNFA765), 2026-12-29: linux-firmware 20261224's WCN6855 amss.bin
    # (WLAN.HSP.1.1-03125 ...LITE-3.6510.45) never starts - "MHI did not enter
    # READY state" (-110) at every boot. Kernel 7.4 with 20261124's files
    # (...3.6510.41) works (tested in a boot entry), so the firmware, not the
    # kernel. mkBefore: these come first in the firmware set and win the
    # same-name files. Try dropping the pin when linux-firmware moves on.
    (lib.mkIf (cfg.wcn6855Firmware != null) {
      hardware.firmware = lib.mkBefore [ (wcn6855 cfg.wcn6855Firmware) ];
    })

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
