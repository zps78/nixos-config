# ../../home/users/sc.nix
{ pkgs, lib, osConfig, ... }:

{
  ############################################################
  # Home Manager basics
  ############################################################

  home.username                                  = "sc";
  home.homeDirectory                             = "/home/sc";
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
    bambu-studio.enable                          = false;            # PC Software for BambuLab's 3D printers
    blender.enable                               = true;             # 3D Creation/Animation/Publishing System
    f3d.enable                                   = true;             # Fast minimalist 3D viewer (VTK)
    freecad.enable                               = true;             # General purpose Open Source 3D CAD/MCAD/CAx/CAE/PLM modeler
    freecad.mcp.enable                           = true;             # freecad-mcp, see modules/apps-user/freecad.nix for the manual Claude Desktop config step
    freecad.gpt4freecad.enable                   = false;            # GPT4FreeCAD addon, can use kraken's Strata (see modules/apps-user/freecad.nix)
    openscad.enable                              = true;             # 3D parametric model compiler
    orca-slicer.enable                           = false;            # G-code generator for 3D printers

    # programming
    godot.enable                                 = true;             # Free and Open Source 2D and 3D game engine
    claude-code.enable                           = true;             # Claude Code CLI
    vscode.enable                                = true;             # Visual Studio Code (Microsoft build: marketplace, Settings Sync, remote dev)
    vscodium.enable                              = false;            # VS Code without MS branding/telemetry/licensing
    zed.enable                                   = true;             # High-performance, multiplayer code editor from the creators of Atom and Tree-sitter

    # office and productivity
    office.enable                                = true;             # Office suite that combines text, spreadsheet and presentation editors
    xournalpp.enable                             = true;             # Xournal++ is a handwriting Notetaking software with PDF annotation support
  # pdfarranger                                  > on by default (modules/apps-user/pdfarranger.nix)
    proton-pass.enable                           = true;             # Desktop application for Proton Pass
    remmina.enable                               = false;            # Remote desktop client (RDP/VNC/SSH/SPICE)
    telegram.enable                              = true;             # Telegram Desktop messaging app
    thunderbird.enable                           = false;            # Full-featured e-mail client
    winapps.enable                               = false;            # Seamless Windows apps (RDP into karma's Office VM)

    # trading (on every host that mounts the trading share)
    bookmap.enable                               = osConfig.myShares.nfs-trading.enable; # Order flow / market depth trading platform (native, FHS)
    sierrachart.enable                           = osConfig.myShares.nfs-trading.enable; # Trading and charting platform (Wine)

    # Emulation / virtualization
    bottles.enable                               = true;             # Easy-to-use wineprefix manager
  # libvirt                                      > enable service in the host's configuration.nix
  # wine                                         > enable feature in the host's configuration.nix

    # gaming
    chiaki-ng.enable                             = true;             # Next-Generation of Chiaki (the open-source remote play client for PlayStation)
    lutris.enable                                = true;             # Open Source gaming platform for GNU/Linux
    minecraft.enable                             = true;             # via Prism Launcher - mod/instance management, Microsoft account login
    moonlight.enable                             = true;             # Play your PC games on almost any device
  # steam                                        > enable feature in the host's configuration.nix

    # media editing
    ardour.enable                                = true;             # Multi-track hard disk recording software
    audacity.enable                              = true;             # Sound editor with graphical UI
    guitar.enable                                = true;             # Guitar through the computer: Scarlett control, Guitarix, amp-sim plug-ins
    easyeffects.enable                           = true;             # System-wide audio effects (EQ, compressor, limiter)
    handbrake.enable                             = true;             # Tool for converting video files and ripping DVDs
    losslesscut.enable                           = true;             # Swiss army knife of lossless video/audio editing
    mkvtoolnix.enable                            = true;             # Cross-platform tools for Matroska
    obs-studio.enable                            = true;             # Free and open source software for video recording and live streaming

    # media players
    cava.enable                                  = true;             # Console audio visualizer (ALSA/PipeWire)
    iptvnator.enable                             = false;            # Cross-platform IPTV player application with support for m3u/m3u8 playlists, favorites, TV guide, and TV archive/catchup
    freetube.enable                              = false;            # Open Source YouTube app for privacy
    mpv.enable                                   = true;             # General-purpose media player, fork of MPlayer and mplayer2 ( + uosc + thumbfast )
    plex-tui.enable                              = false;            # Terminal Plex client for browsing and watching media
    plex.enable                                  = true;             # Media library streaming server
    spotatui.enable                              = false;            # Fully standalone Spotify client for the terminal
    spotify.enable                               = true;             # Play music from the Spotify music service
    vlc.enable                                   = false;            # Cross-platform media player and streaming server

    # image editors
    gimp.enable                                  = true;             # GNU Image Manipulation Program
    darktable.enable                             = false;            # Virtual lighttable and darkroom for photographers
    krita.enable                                 = true;             # Free and open source painting application

    # web browsers
    brave.enable                                 = true;             # Privacy-oriented browser for Desktop and Laptop computers
    zen-browser.enable                           = true;             # Privacy-focused internet browser
  };

  programs.git = {
    enable = true;
    settings = {
      user = {
        name = "sc";
        email = "mostly@kepler";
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

  # ----------------------
  # Optional: autostart scripts or custom config can go here
  # ----------------------

}
