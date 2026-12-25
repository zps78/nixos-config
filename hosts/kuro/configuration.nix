# ../../hosts/kuro/configuration.nix
{ lib, pkgs, ... }:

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
  networking.hostName                            = "kuro";
  networking.interfaces = {                                                    # set WOL for wired interfaces
#   enp4s0.wakeOnLan.enable                      = true;                       # atlantis nic
#   enp5s0.wakeOnLan.enable                      = true;                       # intel nic
  };

  # Fleet SSH access - dedicated key for reaching the rest of the fleet
  # (kepler/kimi/krugerrand/kraken/karma). See home/users/zp.nix for
  # the SSH client config that uses this, and secrets/secrets.nix for
  # recipients.
  age.secrets.kuro-fleet-key = {
    file  = ../../secrets/kuro-fleet-key.age;
    owner = "zp";
    mode  = "0400";
  };

  myDesktop.stack                                = "niri";                     # choose from: "kde" "niri" "none"
  myDesktop.primaryUser                          = "zp";
  myDesktop.idle.enable                          = true;                       # laptop

  myHardware = {
    bluetooth.enable                             = true;                       # enable bluetooth on this host
    fingerprint.enable                           = true;                       # enable fingerprint on this host
    memtest.enable                               = false;                      # MemTest86+ entry in the systemd-boot menu
    wwan.enable                                  = true;                       # enable wwan mhi driver and install modem manager

    keyboard.layout                              = "pt";                       # keyboard layout for X11/Wayland and console ("pt" "us" "gb")
    keyboard.secondary.layout                    = "gb";                       # secondary keyboard layout (not available on tty)
    gpuVendor                                    = "intel";                    # choose from: "hybrid" "nvidia" "amd" "intel"
    ramGB                                        = 32;                         # this host's actual installed RAM (GB)
  };

  myNetwork = {
    tailscale.enable                             = true;
    wifi.enable                                  = true;
  };

  myServices = {
    battery.enable                               = true;                       # battery support
    battery.tlp.enable                           = true;                       # TLP: low-power profile and no turbo on battery
    battery.tlp.usbDenylist                      = [ "06cb:00bd" "8087:0033" ];  # fingerprint reader, Bluetooth
    brother-ads-4300n.enable                     = true;                       # Brother ADS-4300N network document scanner
    brother-hl-l8230cdw.enable                   = true;                       # Brother HL-L8230CDW network color laser printer
    docker.enable                                = false;                      # group membership auto-follows via modules/services/docker.nix
    aiStack.enable                               = false;                      # Ollama + Open WebUI + ComfyUI, GPU-accelerated (docker)
    libvirt.enable                               = false;                      # group membership auto-follows via modules/services/libvirt.nix
    ssh.enable                                   = true;
    ssh.passwordAuth                             = false;                      # keep disabled for security
    ssh.authorizedKeys                           = [
      "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAILsHK3x6UPpNqhnV0t+MMdMb1iuy1xDLBfFk1UL4TMa9 krugerrand-fleet-access"
    ];
    sunshine.enable                              = false;                      # group membership auto-follows via modules/services/sunshine.nix
    waydroid.enable                              = true;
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
    citizen-card.enable                          = true;                       # Portuguese Citizen Card eID (reader + Autenticacao.Gov)
    claude-desktop.enable                        = true;                       # Anthropic's Claude Desktop app
    data-rescue.enable                           = false;
    kde-connect.enable                           = true;
    proxmark3.enable                             = true;                       # Proxmark3 RFID/NFC tooling (Iceman client, udev rule)
    remoteBuilder.enable                         = true;                       # offload big builds to kraken (always-on 5950X); local fallback
    steam.enable                                 = false;
    wine.enable                                  = true;
  };

  # Per-host app toggles for zp (the shared list lives in home/users/zp.nix)
  home-manager.users.zp.myApps = {
    nextcloud-client.enable                      = true;                       # sync with kraken's cloud.jpc.onl
    proton-bridge.enable                         = true;                       # local IMAP/SMTP for Proton Mail (for Thunderbird)
    thunderbird.enable                           = lib.mkForce true;           # off in the shared list; mail + Nextcloud contacts (CardDAV)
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

  # AppImages run like normal programs (binfmt hands them to appimage-run):
  # FluidVoice's Linux beta (local dictation) ships only as an x86-64 AppImage
  programs.appimage = {
    enable                                       = true;
    binfmt                                       = true;
  };

  # System packages
  environment.systemPackages                     = [
    # `fluidvoice [args]` = the newest ~/Applications/FluidVoice*.AppImage
    # (downloaded by hand from fluidvoice.com/linux, closed beta binary), so
    # the niri bind (Copilot key -> --toggle, home/users/zp/niri/binds.kdl)
    # survives version bumps in the file name.
    # Run as a native Wayland app: the AppImage's GTK hook forces
    # GDK_BACKEND=x11, and through xwayland-satellite the recording overlay
    # has no transparency (black block + frame). Each version is unpacked
    # once into ~/.cache/fluidvoice-wayland/<size-mtime> with that line
    # switched to wayland. On Wayland it needs WebKit's DMA-BUF renderer and
    # compositing mode off - with DMA-BUF off alone it died silently
    # (tested 2026-12-25). The overlay's niri rule: dotfiles/niri/window-rules.kdl
    (pkgs.writeShellScriptBin "fluidvoice" ''
      set -eu
      app=$(ls -t "$HOME"/Applications/FluidVoice*.AppImage 2>/dev/null | head -1 || true)
      if [ -z "$app" ]; then
        echo "no FluidVoice AppImage in ~/Applications" >&2
        ${pkgs.libnotify}/bin/notify-send "FluidVoice" "No FluidVoice AppImage in ~/Applications"
        exit 1
      fi
      base="''${XDG_CACHE_HOME:-$HOME/.cache}/fluidvoice-wayland"
      dir="$base/$(stat -c %s-%Y "$app")"
      if [ ! -x "$dir/AppRun" ]; then
        mkdir -p "$base"
        rm -rf "$base"/*                         # older versions, half-done unpacks
        ${pkgs.appimage-run}/bin/appimage-run -x "$dir.tmp" "$app" >/dev/null
        chmod -R u+w "$dir.tmp"
        hook="$dir.tmp/apprun-hooks/linuxdeploy-plugin-gtk.sh"
        grep -q '^export GDK_BACKEND=x11' "$hook"   # layout changed? stop rather than run it unpatched
        sed -i 's/^export GDK_BACKEND=x11/export GDK_BACKEND=wayland/' "$hook"
        mv "$dir.tmp" "$dir"
      fi
      export WEBKIT_DISABLE_DMABUF_RENDERER=1 WEBKIT_DISABLE_COMPOSITING_MODE=1
      # `--`: appimage-run's getopts would take --toggle as its own option
      exec ${pkgs.appimage-run}/bin/appimage-run -w "$dir" -- "$@"
    '')
  ];

  # Intel AX211 Wi-Fi: the firmware crashed repeatedly (NMI_INTERRUPT_LMAC_FATAL,
  # 2026-11-26..12-01; a crash loop on 11-30 needed two reboots, once a
  # full power-off). Power saving off - the usual trigger. Costs some battery.
  boot.extraModprobeConfig                       = ''
    options iwlwifi power_save=0
    options iwlmvm power_scheme=1
  '';

  # System state version
  system.stateVersion                            = "25.11";
}
