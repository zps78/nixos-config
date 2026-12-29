# ../../hosts/kepler/wifi-test.nix
#
# TEMPORARY (2026-12-29): which half of the 2026-12-26 update stops kepler's WCN6855
# (QCNFA765, ath11k_pci) from starting - "MHI did not enter READY state" at every boot on
# kernel 7.4 + linux-firmware 20261224, while 7.3.x with the older firmware starts fine.
# Two extra boot entries, each changing one thing:
#   wifi-old-firmware   kernel 7.4, the WCN6855 files from linux-firmware 20261124
#                       (uncompressed .bin - the loader tries those before the .zst)
#   wifi-kernel-7-3     kernel 7.3, today's firmware
# Remove this file (and its import) once the answer is in the config.
{ config, lib, pkgs, ... }:

let
  oldFirmware = pkgs.fetchzip {
    url = "https://gitlab.com/api/v4/projects/kernel-firmware%2Flinux-firmware/repository/archive.tar.gz?sha=refs%2Ftags%2F20261124";
    hash = "sha256-7iWet8RejUgm9L2oiZkUiWoW7NvtKZ+fBaVDFgGLcnM=";
    extension = "tar.gz";
  };
  # only the WCN6855 files. The source has hw2.0 alone; hw2.1 (kepler's chip) is made of
  # links at install time (WHENCE "Link:" lines) - copied the same way here, nfa765 included
  oldWcn6855 = pkgs.runCommand "wcn6855-firmware-20261124" { } ''
    d=$out/lib/firmware/ath11k/WCN6855
    mkdir -p $d
    cp -rL ${oldFirmware}/ath11k/WCN6855/hw2.0 $d/
    mkdir -p $d/hw2.1/nfa765
    for f in regdb.bin board-2.bin amss.bin m3.bin; do cp $d/hw2.0/$f $d/hw2.1/; done
    for f in amss.bin m3.bin; do cp $d/hw2.0/nfa765/$f $d/hw2.1/nfa765/; done
  '';
in
{
  specialisation = {
    wifi-old-firmware.configuration = {
      system.nixos.tags = [ "wifi-old-firmware" ];
      hardware.firmware = lib.mkBefore [ oldWcn6855 ];
    };
    wifi-kernel-7-3.configuration = {
      system.nixos.tags = [ "wifi-kernel-7-3" ];
      boot.kernelPackages = lib.mkForce pkgs.linuxPackages_7_3;
    };
  };
}
