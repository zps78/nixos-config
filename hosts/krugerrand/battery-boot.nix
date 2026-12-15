# ../../hosts/krugerrand/battery-boot.nix
#
# A second boot entry, "battery": the NVIDIA dGPU switched off completely.
# Measured 2026-12-15, undocked: ~17-18 W idle whichever GPU niri renders
# on - the NVIDIA driver reports "Runtime D3 status: Not supported" on this
# X1 Extreme Gen 4i, so with the driver loaded the GPU never powers down.
# Here the driver isn't loaded at all and the GPU's PCI functions are
# removed at boot (nixos-hardware common/gpu/nvidia/disable.nix, copied),
# so the kernel can put the root port (00:01.0) into D3cold.
# Cost: the dock's displays hang off the NVIDIA GPU - they don't work in
# this entry. Docked -> boot the normal entry.
#
# Check after booting it: 01:00.0 gone from /sys/bus/pci/devices,
# /sys/bus/pci/devices/0000:00:01.0/power/runtime_status = suspended,
# /sys/class/power_supply/BAT0/power_now vs the ~17-18 W baseline.
{ lib, pkgs, ... }:

{
  specialisation.battery.configuration = {
    system.nixos.tags = [ "battery" ];
    myHardware.gpuVendor = lib.mkForce "intel";

    # --- nixos-hardware common/gpu/nvidia/disable.nix (2026-12-15) ---
    boot.extraModprobeConfig = ''
      blacklist nouveau
      options nouveau modeset=0
    '';
    services.udev.extraRules = ''
      # Remove NVIDIA USB xHCI Host Controller devices, if present
      ACTION=="add", SUBSYSTEM=="pci", ATTR{vendor}=="0x10de", ATTR{class}=="0x0c0330", ATTR{power/control}="auto", ATTR{remove}="1"

      # Remove NVIDIA USB Type-C UCSI devices, if present
      ACTION=="add", SUBSYSTEM=="pci", ATTR{vendor}=="0x10de", ATTR{class}=="0x0c8000", ATTR{power/control}="auto", ATTR{remove}="1"

      # Remove NVIDIA Audio devices, if present
      ACTION=="add", SUBSYSTEM=="pci", ATTR{vendor}=="0x10de", ATTR{class}=="0x040300", ATTR{power/control}="auto", ATTR{remove}="1"

      # Remove NVIDIA VGA/3D controller devices
      ACTION=="add", SUBSYSTEM=="pci", ATTR{vendor}=="0x10de", ATTR{class}=="0x03[0-9]*", ATTR{power/control}="auto", ATTR{remove}="1"
    '';
    boot.blacklistedKernelModules = [ "nouveau" "nvidia" "nvidia_drm" "nvidia_modeset" ];
    # --- end copy ---

    # niri's debug.kdl (hosts/krugerrand/niri/debug.kdl) points at the
    # NVIDIA render node, which doesn't exist here: niri on Intel, its default.
    home-manager.sharedModules = [{
      xdg.configFile."niri/debug.kdl".source = lib.mkForce (pkgs.writeText "niri-debug-battery.kdl" ''
        // krugerrand "battery" boot entry: NVIDIA GPU off, niri renders on Intel
        debug {
        }
      '');
    }];
  };
}
