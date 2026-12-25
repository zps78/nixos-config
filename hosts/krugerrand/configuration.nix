# ../../hosts/krugerrand/configuration.nix
{ pkgs, ... }:

{
  # Import modules
  imports = [
    ./hardware-configuration.nix
    ./desk-layout.nix             # second desk: Lenovo pair around/next to the panel by lid state
    ../../modules/desktop
    ../../modules/apps-system
    ../../modules/hardware
    ../../modules/networking
    ../../modules/shares
    ../../modules/services
    ../../modules/system
  ];

  # Networking
  networking.hostName                            = "krugerrand";
  networking.interfaces = {                                                    # set WOL for wired interfaces
#   enp4s0.wakeOnLan.enable                      = true;                       # atlantis nic
#   enp5s0.wakeOnLan.enable                      = true;                       # intel nic
  };

  # Fleet SSH access - dedicated key for reaching the rest of the fleet
  # (kepler/kimi/kuro/kraken/karma). See home/users/zp.nix for the SSH
  # client config that uses this, and secrets/secrets.nix for
  # recipients.
  age.secrets.krugerrand-fleet-key = {
    file  = ../../secrets/krugerrand-fleet-key.age;
    owner = "zp";
    mode  = "0400";
  };

  # LTS kernel (6.18), not linuxPackages_latest (7.3): on 7.3 the NVIDIA
  # driver decides at load time that runtime D3 is "Not supported", so the
  # dGPU never powers down (~17-18 W idle undocked, 2026-12-15). Same driver
  # on 6.18 reports "Enabled (fine-grained)" - CachyOS thread 38181 (RTX
  # 3050 Ti / 5060 laptops, niri 26.04), fixed in CachyOS by a kernel patch
  # (linux-cachyos PR 1096). Back to latest once a NixOS 7.3+ kernel has it.
  boot.kernelPackages                            = pkgs.linuxPackages;

  # BIOS sleep state is "Windows and Linux" (Modern Standby -> s2idle, kept by
  # the user 2026-12-15): let the NVIDIA driver use its S0ix path for
  # suspend (video memory kept in self-refresh) instead of the S3-style
  # save/restore it defaults to. Check: /proc/driver/nvidia/params
  # EnableS0ixPowerManagement: 1, and a lid-closed night's battery drop.
  boot.extraModprobeConfig                       = "options nvidia NVreg_EnableS0ixPowerManagement=1";

  myDesktop.stack                                = "niri";                     # choose from: "kde" "niri" "none"
  myDesktop.primaryUser                          = "zp";
  myDesktop.idle.enable                          = true;                       # laptop

  # niri renders on the NVIDIA dGPU here (hosts/krugerrand/niri/debug.kdl).
  # NVIDIA's GL driver keeps a large free-buffer pool per process, which in
  # a Wayland compositor means hundreds of MB of VRAM - niri's NVIDIA notes
  # recommend this application profile to cap it.
  environment.etc."nvidia/nvidia-application-profiles-rc.d/50-limit-free-buffer-pool-in-wayland-compositors.json".text = builtins.toJSON {
    rules = [ { pattern = { feature = "procname"; matches = "niri"; }; profile = "Limit Free Buffer Pool On Wayland Compositors"; } ];
    profiles = [ { name = "Limit Free Buffer Pool On Wayland Compositors"; settings = [ { key = "GLVidHeapReuseRatio"; value = 0; } ]; } ];
  };

  myHardware = {
    bluetooth.enable                             = true;                       # enable bluetooth on this host
    fingerprint.enable                           = true;                       # enable fingerprint on this host
    memtest.enable                               = false;                      # MemTest86+ entry in the systemd-boot menu
    wwan.enable                                  = false;                      # enable wwan mhi driver and install modem manager

    keyboard.layout                              = "pt";                       # keyboard layout for X11/Wayland and console ("pt" "us" "gb")
    keyboard.secondary.layout                    = null;                       # secondary keyboard layout (not available on tty)
    gpuVendor                                    = "hybrid";                   # choose from: "hybrid" "nvidia" "amd" "intel"
    ramGB                                        = 64;                         # this host's actual installed RAM (GB)
  };

  myNetwork = {
    tailscale.enable                             = true;
    wifi.enable                                  = true;
  };

  myServices = {
    battery.enable                               = true;                       # battery support
    battery.tlp.enable                           = true;                       # TLP: low-power profile and no turbo on battery
    battery.tlp.usbDenylist                      = [ "06cb:00f9" "8087:0032" ];  # fingerprint reader, Bluetooth
    brother-ads-4300n.enable                     = true;                       # Brother ADS-4300N network document scanner
    brother-hl-l8230cdw.enable                   = true;                       # Brother HL-L8230CDW network color laser printer
    docker.enable                                = false;                      # group membership auto-follows via modules/services/docker.nix
    aiStack.enable                               = false;                      # Ollama + Open WebUI + ComfyUI, GPU-accelerated (docker)
    libvirt.enable                               = true;                       # group membership auto-follows via modules/services/libvirt.nix
    ssh.enable                                   = true;
    ssh.passwordAuth                             = false;                      # keep disabled for security
    ssh.authorizedKeys                           = [
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIF0omZkhZ//fafpUbFHlcFQyKY8UHIbaCzbD8PAkBsMv kuro-fleet-access"
    ];
    sunshine.enable                              = false;                      # group membership auto-follows via modules/services/sunshine.nix
    waydroid.enable                              = false;
    waydroid.extras                              = [ "microg" "widevine" "libhoudini" ]; # Intel CPU -> libhoudini, not libndk
  };

  myShares = {
    nfs-backup.enable                            = true;
    nfs-home.enable                              = true;
    nfs-media.enable                             = true;
    nfs-paperless.enable                         = true;
    nfs-torrents.enable                          = true;
    nfs-trading.enable                           = true;
  };

  myFeatures = {
    android.enable                               = true;                       # ADB, scrcpy, APK tools
    brave-policies.enable                        = true;                       # Brave managed policy JSON: block Google GSI, no translate offer, no password save, no telemetry
    citizen-card.enable                          = false;                      # Portuguese Citizen Card eID (reader + Autenticacao.Gov)
    claude-desktop.enable                        = false;                      # Anthropic's Claude Desktop app
    data-rescue.enable                           = false;
    fluidvoice.enable                            = true;                       # FluidVoice local dictation (AppImage in ~/Applications; luminous RemoteDesktop portal for auto-paste)
    kde-connect.enable                           = true;
    proxmark3.enable                             = false;                      # Proxmark3 RFID/NFC tooling (Iceman client, udev rule)
    remoteBuilder.enable                         = true;                       # offload big builds to kraken (always-on 5950X); local fallback
    steam.enable                                 = true;
    wine.enable                                  = true;
  };

  # Users
  users.users.zp = {
    isNormalUser                                 = true;
    description                                  = "zp";
    extraGroups = [
                                                   "wheel"
                                                   "networkmanager"
                                                   "audio"
                                                   "video"
                                                   "render"
    ];
  };

  # Miguel's account (as on kepler). Password: set with `sudo passwd sc`.
  users.users.sc = {
    isNormalUser                                 = true;
    description                                  = "sc";
    extraGroups = [
                                                   "wheel"
                                                   "networkmanager"
                                                   "audio"
                                                   "video"
                                                   "render"
    ];
  };

  # Display manager - auto login
  services.displayManager.autoLogin = {
    enable                                       = false;
    user                                         = "zp";
  };

  # Prevent idle suspend (desktop / remote / gaming stability)
  services.logind.settings.Login = {
#   IdleAction                                   = "ignore";
#   IdleActionSec                                = "0";
    HandleLidSwitch                              = "suspend";
    HandleLidSwitchExternalPower                 = "suspend";
#   HandleLidSwitchDocked                        = "ignore";
  };

  # Libinput - unused on niri (its own input.kdl handles this); would apply under kde
# services.libinput.enable                       = true;
# services.libinput.touchpad.naturalScrolling    = true;
# services.libinput.mouse.naturalScrolling       = true;

  # System packages
# environment.systemPackages                     = with pkgs; [
#
# ];

  # System state version
  system.stateVersion                            = "25.11";
}
