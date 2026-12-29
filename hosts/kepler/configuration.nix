# ../../hosts/kepler/configuration.nix
{ ... }:

{
  # Import modules
  imports = [
    ./hardware-configuration.nix
    ../../modules/desktop
    ../../modules/apps-system
    ../../modules/hardware
    ../../modules/networking
    ../../modules/shares
    ../../modules/services
    ../../modules/system
  ];

  # Networking
  networking.hostName                            = "kepler";
  networking.interfaces = {                                                    # set WOL for wired interfaces
#   enp4s0.wakeOnLan.enable                      = true;                       # atlantis nic
#   enp5s0.wakeOnLan.enable                      = true;                       # intel nic
  };

  # Outbound key to reach kraken as a distributed-build client (nix-daemon
  # runs as root, so owned by root here rather than the zp-owned pattern
  # kuro/krugerrand use - there's no interactive admin use for this one).
  # See modules/system/remote-builders.nix and secrets/secrets.nix.
  age.secrets.kepler-fleet-key = {
    file  = ../../secrets/kepler-fleet-key.age;
    owner = "root";
    mode  = "0400";
  };

  myDesktop.stack                                = "niri";                     # choose from: "kde" "niri" "none"
  myDesktop.primaryUser                          = "sc";
  myDesktop.idle.enable                          = true;                       # laptop

  myHardware = {
    bluetooth.enable                             = true;                       # enable bluetooth on this host
    fingerprint.enable                           = true;                       # enable fingerprint on this host
    memtest.enable                               = false;                      # MemTest86+ entry in the systemd-boot menu
    audio.ucmFixedBoot.enable                    = true;                       # create the ACP DMIC mic-mute LED control (LED stuck on without it)
    wwan.enable                                  = false;                      # enable wwan mhi driver and install modem manager

    keyboard.layout                              = "pt";                       # keyboard layout for X11/Wayland and console ("pt" "us" "gb")
    keyboard.secondary.layout                    = null;                       # secondary keyboard layout (not available on tty)
    gpuVendor                                    = "amd";                      # choose from: "hybrid" "nvidia" "amd" "intel"
    ramGB                                        = 16;                         # this host's actual installed RAM (GB)
  };

  myNetwork = {
    tailscale.enable                             = true;
    wifi.enable                                  = true;
    wifi.unloadOnSleep                           = "ath11k_pci";               # WCN6855: fails to resume, then hangs until a power-off - driver out for sleep (modules/networking/wifi.nix)
    wifi.wcn6855Firmware                         = { version = "20261124"; hash = "sha256-7iWet8RejUgm9L2oiZkUiWoW7NvtKZ+fBaVDFgGLcnM="; };   # 20261224's WCN6855 firmware never starts (MHI -110) - tested 2026-12-29
  };

  myServices = {
    battery.enable                               = true;                       # battery support
    battery.tlp.enable                           = true;                       # TLP: low-power profile and no turbo on battery
#   battery.tlp.usbDenylist                      = [ "06cb:00bd" "8087:0033" ];  # fingerprint reader, Bluetooth
    brother-ads-4300n.enable                     = true;                       # Brother ADS-4300N network document scanner
    brother-hl-l8230cdw.enable                   = true;                       # Brother HL-L8230CDW network color laser printer
    docker.enable                                = false;                      # group membership auto-follows via modules/services/docker.nix
    aiStack.enable                               = false;                      # Ollama + Open WebUI + ComfyUI, GPU-accelerated (docker)
    libvirt.enable                               = false;                      # group membership auto-follows via modules/services/libvirt.nix
    ssh.enable                                   = true;
    ssh.passwordAuth                             = false;                      # keep disabled for security
    ssh.authorizedKeys                           = [
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIF0omZkhZ//fafpUbFHlcFQyKY8UHIbaCzbD8PAkBsMv kuro-fleet-access"
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAILsHK3x6UPpNqhnV0t+MMdMb1iuy1xDLBfFk1UL4TMa9 krugerrand-fleet-access"
    ];
    sunshine.enable                              = false;                      # group membership auto-follows via modules/services/sunshine.nix
    waydroid.enable                              = false;
    waydroid.extras                              = [ "microg" "widevine" "libndk" ]; # AMD CPU -> libndk, not libhoudini
  };

  myShares = {
    nfs-backup.enable                            = false;
    nfs-home.enable                              = false;
    nfs-media.enable                             = false;
    nfs-paperless.enable                         = false;
    nfs-torrents.enable                          = true;
    nfs-trading.enable                           = false;
  };

  myFeatures = {
    android.enable                               = true;                       # ADB, scrcpy, APK tools
    brave-policies.enable                        = true;                       # Brave managed policy JSON: block Google GSI, no translate offer, no password save, no telemetry
    citizen-card.enable                          = false;                      # Portuguese Citizen Card eID (reader + Autenticacao.Gov)
    claude-desktop.enable                        = false;                      # Anthropic's Claude Desktop app
    data-rescue.enable                           = false;
    fluidvoice.enable                            = true;                       # FluidVoice local dictation (AppImage in ~/Applications; auto-paste via the niri virtual keyboard)
    kde-connect.enable                           = true;
    proxmark3.enable                             = false;                      # Proxmark3 RFID/NFC tooling (Iceman client, udev rule)
    remoteBuilder.enable                         = true;                       # offload big builds to kraken (always-on 5950X); local fallback
    steam.enable                                 = true;
    wine.enable                                  = true;
  };

  # Users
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
    user                                         = "sc";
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
