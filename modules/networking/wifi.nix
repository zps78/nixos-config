# modules/networking/wifi.nix
#
# WiFi capability module
#
# Purpose:
# - Enables modern WiFi backend (iwd)
# - Points NetworkManager at that backend
# - Optionally keeps the WiFi card powered during sleep (noD3cold)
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

    noD3cold = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = "17cb:1103";
      description = ''
        PCI vendor:device of a WiFi card that must not lose power during
        sleep (d3cold_allowed = 0, set by udev when the card appears): it
        stays in D3hot and resumes instead of starting from cold.
        null = the kernel's default.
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
    # Card powered during sleep
    ############################################################
    #
    # kepler (QCNFA765, ath11k_pci), 2026-12-29: with the driver loaded the
    # card survived 10 of 11 wakes (one "failed to resume core: -110" on
    # 7.3.9, then hung until a long power-off). Unloading the driver around
    # sleep (tried first) made it worse: reloaded after the wake, the
    # firmware crashed at once (MHI_CB_EE_RDDM), every time. A card coming
    # back from no power is what fails, so it keeps its power (D3hot).
    (lib.mkIf (cfg.noD3cold != null) (let
      ids = lib.splitString ":" cfg.noD3cold;
    in {
      services.udev.extraRules = ''
        ACTION=="add", SUBSYSTEM=="pci", ATTR{vendor}=="0x${builtins.elemAt ids 0}", ATTR{device}=="0x${builtins.elemAt ids 1}", ATTR{d3cold_allowed}="0"
      '';
    }))
  ]);
}
