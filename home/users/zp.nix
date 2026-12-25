# ../../home/users/zp.nix
{ pkgs, lib, osConfig, ... }:

{
  ############################################################
  # Home Manager basics
  ############################################################

  home.username                                  = "zp";
  home.homeDirectory                             = "/home/zp";
  home.stateVersion                              = "25.11";          # release this home was first set up with - never bump on upgrades

  ############################################################
  # Imports (user environment composition)
  ############################################################

  imports = [
    ../../modules/apps-user
    ../common.nix
  ]
  ++ lib.optionals (osConfig.myDesktop.stack == "niri") [
    ../niri.nix
  ];

  ############################################################
  # User applications
  ############################################################

  myApps = {

    # 3d modeling
    bambu-studio.enable                          = true;             # PC Software for BambuLab's 3D printers
    blender.enable                               = false;            # 3D Creation/Animation/Publishing System
    f3d.enable                                   = true;             # Fast minimalist 3D viewer (VTK)
    freecad.enable                               = true;             # General purpose Open Source 3D CAD/MCAD/CAx/CAE/PLM modeler
    freecad.mcp.enable                           = true;             # freecad-mcp, see modules/apps-user/freecad.nix for the manual Claude Desktop config step
    freecad.gpt4freecad.enable                   = true;             # GPT4FreeCAD addon, uses kraken's Strata (see modules/apps-user/freecad.nix)
    openscad.enable                              = false;            # 3D parametric model compiler
    orca-slicer.enable                           = false;            # G-code generator for 3D printers

    # programming
    godot.enable                                 = false;            # Free and Open Source 2D and 3D game engine
    claude-code.enable                           = true;             # Claude Code CLI
    vscode.enable                                = true;             # Visual Studio Code (Microsoft build: marketplace, Settings Sync, remote dev)
    vscode.zoomLevel                             = 1;                # 120% (one Ctrl+= step); written into settings.json, see modules/apps-user/vscode.nix
    vscodium.enable                              = false;            # VS Code without MS branding/telemetry/licensing
    zed.enable                                   = true;             # High-performance, multiplayer code editor from the creators of Atom and Tree-sitter

    # office and productivity
    office.enable                                = true;             # Office suite that combines text, spreadsheet and presentation editors
  # nextcloud-client                             > off by default; on per host (hosts/kuro: home-manager.users.zp.myApps)
    xournalpp.enable                             = true;             # Xournal++ is a handwriting Notetaking software with PDF annotation support
  # pdfarranger                                  > on by default (modules/apps-user/pdfarranger.nix)
    proton-pass.enable                           = true;             # Desktop application for Proton Pass
    remmina.enable                               = true;             # Remote desktop client (RDP/VNC/SSH/SPICE)
    telegram.enable                              = true;             # Telegram Desktop messaging app
    thunderbird.enable                           = false;            # Full-featured e-mail client
    winapps.enable                               = false;            # Seamless Windows apps (RDP into karma's Office VM)

    # trading (on every host that mounts the trading share)
    bookmap.enable                               = osConfig.myShares.nfs-trading.enable; # Order flow / market depth trading platform (native, FHS)
    bookmap.channel                              = "beta";           # channel to seed a fresh install from; updates happen in-app afterwards
    sierrachart.enable                           = osConfig.myShares.nfs-trading.enable; # Trading and charting platform (Wine)

    # Emulation / virtualization
    bottles.enable                               = true;             # Easy-to-use wineprefix manager
  # libvirt                                      > enable service in the host's configuration.nix
  # wine                                         > enable feature in the host's configuration.nix

    # gaming
    chiaki-ng.enable                             = true;             # Next-Generation of Chiaki (the open-source remote play client for PlayStation)
    lutris.enable                                = false;            # Open Source gaming platform for GNU/Linux
    minecraft.enable                             = false;            # via Prism Launcher - mod/instance management, Microsoft account login
    moonlight.enable                             = true;             # Play your PC games on almost any device
  # steam                                        > enable feature in the host's configuration.nix

    # media editing
    ardour.enable                                = false;            # Multi-track hard disk recording software
    audacity.enable                              = true;             # Sound editor with graphical UI
    guitar.enable                                = false;            # Guitar through the computer: Scarlett control, Guitarix, amp-sim plug-ins
    easyeffects.enable                           = true;             # System-wide audio effects (EQ, compressor, limiter)
    handbrake.enable                             = true;             # Tool for converting video files and ripping DVDs
    losslesscut.enable                           = true;             # Swiss army knife of lossless video/audio editing
    mkvtoolnix.enable                            = true;             # Cross-platform tools for Matroska
    obs-studio.enable                            = false;            # Free and open source software for video recording and live streaming

    # media players
    cava.enable                                  = true;             # Console audio visualizer (ALSA/PipeWire)
    iptvnator.enable                             = false;            # Cross-platform IPTV player application with support for m3u/m3u8 playlists, favorites, TV guide, and TV archive/catchup
    freetube.enable                              = true;             # Open Source YouTube app for privacy
    mpv.enable                                   = true;             # General-purpose media player, fork of MPlayer and mplayer2 ( + uosc + thumbfast )
    plex-tui.enable                              = true;             # Terminal Plex client for browsing and watching media
    plex.enable                                  = true;             # Media library streaming server
    spotatui.enable                              = true;             # Fully standalone Spotify client for the terminal
    spotify.enable                               = true;             # Play music from the Spotify music service
    vlc.enable                                   = false;            # Cross-platform media player and streaming server

    # image editors
    gimp.enable                                  = true;             # GNU Image Manipulation Program
    darktable.enable                             = true;             # Virtual lighttable and darkroom for photographers
    krita.enable                                 = true;             # Free and open source painting application

    # web browsers
    brave.enable                                 = true;             # Privacy-oriented browser for Desktop and Laptop computers
    zen-browser.enable                           = true;             # Privacy-focused internet browser
  };

  programs.git = {
    enable = true;
    settings = {
      user = {
        name = "zp";
        email = "mostly@kuro";
      };
      init.defaultBranch = "main";
    };
  };

  home.packages = with pkgs; [

 ## Remote access
  # sunshine        # -> import sunshine.nix in the host's configuration.nix
  # teamviewer

 ## Virtualization / Emulation
  # waydroid        # -> import waydroid.nix in the host's configuration.nix
  ];

  ############################################################
  # Fleet SSH access (kuro + krugerrand - the two admin machines;
  # zp.nix is also used by kepler/kimi as a leaf-only target, which
  # don't get this)
  ############################################################
  #
  # kuro-fleet-key / krugerrand-fleet-key are dedicated keypairs (not
  # the personal GitHub/karma key), one per admin machine, for reaching
  # the rest of the fleet - see secrets/secrets.nix. Each private half
  # is agenix-encrypted, decrypted only on its own host at activation
  # via age.secrets.<host>-fleet-key in that host's configuration.nix.
  # Public halves are plain-text, committed, and added to each target's
  # authorized_keys. (krieger, retired 2026-11-20, was once the second
  # admin machine; krugerrand took that role.)
  #
  programs.ssh = lib.mkIf
    (builtins.elem osConfig.networking.hostName [ "kuro" "krugerrand" ])
    (let
      identityFile =
        "/run/agenix/${osConfig.networking.hostName}-fleet-key";
    in {
      enable = true;

      # home-manager's enableDefaultConfig (on by default) is slated for
      # removal - this is its own documented migration snippet, copied
      # verbatim, so switching it off is a pure no-op rather than a
      # behavior change.
      enableDefaultConfig = false;

      settings = {
        "*" = {
          ForwardAgent = false;
          AddKeysToAgent = "no";
          Compression = false;
          ServerAliveInterval = 0;
          ServerAliveCountMax = 3;
          HashKnownHosts = false;
          UserKnownHostsFile = "~/.ssh/known_hosts";
          ControlMaster = "no";
          ControlPath = "~/.ssh/master-%r@%n:%p";
          ControlPersist = "no";
        };

        kepler = {
          User = "sc";
          IdentityFile = identityFile;
          IdentitiesOnly = true;
        };
        kimi = {
          User = "zp";
          IdentityFile = identityFile;
          IdentitiesOnly = true;
        };
        # karma isn't part of this flake (Unraid) - its authorized_keys
        # is managed by hand over SSH, not by nix.
        karma = {
          User = "root";
          IdentityFile = identityFile;
          IdentitiesOnly = true;
        };
        # t470p runs Windows 11 IoT LTSC, not this flake - Windows'
        # OpenSSH server, key-only, with the kuro + krugerrand fleet keys
        # in administrators_authorized_keys (set up by the install kit's
        # post-install.ps1). Deliberately not on the tailnet (it's a
        # machine we don't control, and fleet hosts accept Tailscale
        # SSH), so it's only reachable on the home LAN.
        t470p = {
          HostName = "192.168.1.167";
          User = "Joana";
          IdentityFile = identityFile;
          IdentitiesOnly = true;
        };
      }
      # Each admin machine also reaches the other one, not itself.
      // lib.optionalAttrs (osConfig.networking.hostName == "kuro") {
        krugerrand = {
          User = "zp";
          IdentityFile = identityFile;
          IdentitiesOnly = true;
        };
      }
      // lib.optionalAttrs (osConfig.networking.hostName == "krugerrand") {
        kuro = {
          User = "zp";
          IdentityFile = identityFile;
          IdentitiesOnly = true;
        };
      };
    });

  # ----------------------
  # Optional: autostart scripts or custom config can go here
  # ----------------------

}
