# ../../home/niri.nix
#
# niri + Noctalia specific home config. Shared/desktop-agnostic bits live
# in ./common.nix. Imported only when osConfig.myDesktop.stack == "niri".
{ lib, pkgs, config, osConfig, ... }:

let
  adwaitaGreyFolders = pkgs.callPackage ./lib/adwaita-grey-folders.nix { };
  wallpapersDir = builtins.path { path = ../wallpapers; name = "wallpapers"; };
in
{
  # ===========================================================================
  # Applications gated to niri specifically
  # ===========================================================================

  home.packages = with pkgs; [
    nautilus
    papers               # ships the GNOME/freedesktop .thumbnailer for PDFs, also the default PDF/comic-book/djvu viewer - GTK4/libadwaita, evince's successor, but drops postscript/eps/dvi/xps support evince had (see home/mime.nix)
    ffmpegthumbnailer    # ships the GNOME/freedesktop .thumbnailer for video
    adwaita-icon-theme   # generic MIME icons (zip, xlsx, etc.) for GTK apps
    adwaitaGreyFolders   # Adwaita-Grey-Folders icon theme (defined above) - set active via dconf org/gnome/desktop/interface icon-theme below
    loupe                # Image viewer - replaces gwenview, same GTK4/libadwaita family as nautilus itself
    file-roller          # Archive manager - replaces ark, what nautilus's own compress/extract actions are built around ("roller" isn't a real package - this is almost certainly what was meant)
    foliate              # E-book reader (epub/mobi/azw3) - papers doesn't cover these, same gap evince had before it
    baobab               # Disk usage analyzer - replaces qdirstat (Qt widget app). Simpler than qdirstat (no cleanup actions/bulk-select), but that's fine for how it's actually used - quick visual check, not active cleanup
    gnome-disk-utility   # Disks/partition manager + USB image writer - replaces both KDE Partition Manager and usbimager. Ships no polkit .policy of its own (unlike gparted/partitionmanager) - it talks to udisks2's own already-registered system actions, so no special system-level placement needed like those did.
    gnome-calculator     # Application that solves mathematical equations and is suitable as a default application in a Desktop environment (themes natively, unlike kcalc did)
    meld                 # Visual diff and merge tool
    pinta                # Drawing/editing program modeled after Paint.NET

    # qt6ct patched (from the AUR qt6ct-kde package) so it reads KDE
    # color schemes / KF6 config - lets Noctalia theme Qt/KDE apps
    # through ~/.config/qt6ct. Patch vendored to avoid an eval-time
    # fetch from aur.archlinux.org. Kept installed even with no KDE
    # apps left by default, so any Qt/KDE app added later just works.
    (kdePackages.qt6ct.overrideAttrs (oldAttrs: {
      patches = (oldAttrs.patches or []) ++ [
        ./patches/qt6ct-noctalia-theming.patch
      ];
    }))
  ];

  # ===========================================================================
  # Noctalia (bar / shell / theme generator)
  # ===========================================================================

  programs.noctalia = {
    enable = true;

    # Run the shell/bar as a systemd user service (restart-on-failure,
    # ordered after graphical-session.target) instead of niri
    # spawn-at-startup. niri imports WAYLAND_DISPLAY / NIRI_SOCKET into the
    # user manager, so the bar's niri IPC still works.
    systemd.enable = true;

    #
    # These are declarative *defaults*. Noctalia's Settings GUI writes to
    # ~/.local/state/noctalia/settings.toml, which wins over this file - so
    # if a value here doesn't take, it's been overridden in the GUI and
    # needs resetting there.
    #
    settings = let
      settingsBase = {
      shell = {
        # Native themed polkit agent (replaces polkit-gnome). Needed for
        # the greeter appearance-sync prompt among other things.
        polkit_agent = true;

        # Start typing in niri's Overview to filter / launch.
        niri_overview_type_to_launch_enabled = true;

        # Built-in clipboard manager (keybind in this user's niri/binds.kdl,
        # see home/users/<name>/niri/binds.kdl).
        clipboard_enabled = true;

        # Alt-Tab in most-recently-used order, not layout order.
        window_switcher.mru = true;

        # Frosted-glass panel surfaces. niri has no compositor blur; the
        # blur is drawn by Noctalia itself (see [backdrop] below).
        panel.transparency_mode = "glass";

        # Close the screenshot annotation editor once a copy succeeds.
        screenshot.close_on_copy = true;

        # Also surface calculator results in unprefixed launcher search.
        launcher.providers.calculator = {
          prefix = "calc";
          global = true;
        };

        # No close button on panel surfaces; no shell open/close animation.
        show_close_buttons = false;
        animation.enabled = false;

        # Auto-sync the greeter's appearance with the live theme.
        greeter_sync.auto_sync = true;

        # Re-use the last screenshot region instead of re-selecting.
        screenshot.remember_last_region = true;
        # Save to ~/Screenshots (Noctalia expands ~ and creates it on first use).
        screenshot.directory = "~/Screenshots";
      };

      # Blur + tint drawn behind Noctalia's own panels / launcher.
      backdrop = {
        enabled = true;
        blur_intensity = 0.5;
        tint_intensity = 0.3;
      };

      # Blue-light filter; day/night boundaries come from [location].
      nightlight = {
        enabled = true;
        temperature_day = 6500;
        temperature_night = 3800;
      };

      # One "where am I": feeds night light and weather. Pinned rather
      # than IP-resolved.
      location = {
        auto_locate = false;
        address = "Maia, Porto, Portugal";
      };

      # Force dark; palette follows the wallpaper (vibrant extraction),
      # with Gruvbox/Oxocarbon as the fallback palette when source isn't
      # "wallpaper".
      theme = {
        mode = "dark";
        source = "wallpaper";
        wallpaper_scheme = "vibrant";
        builtin = "Gruvbox";
        community_palette = "Oxocarbon";
      };

      # Default wallpaper for every output (seeded into ~/Pictures/wallpapers
      # from the repo's wallpapers/ by home.activation.seedWallpapers below).
      # Picking another in the GUI saves to settings.toml and wins over this.
      wallpaper.default.path = "${config.home.homeDirectory}/Pictures/wallpapers/big-sur-6.jpg";

      # Lock screen fade transition.
      lockscreen.transition = [ "fade" ];

      # Open-Meteo, no API key. Coordinates from [location].
      weather.enabled = true;

      # Month grid + control-center calendar tab. Proton Calendar has no
      # CalDAV; event sync is added at runtime instead: in Proton
      # Calendar, Share -> Share with anyone -> create a link, then
      # Noctalia Settings -> Calendar -> Add Account -> ICS URL -> paste
      # it. No credentials needed (read-only), so nothing to keep here.
      calendar.enabled = true;

      # Widget frameworks for the desktop and lock screen. Placement is
      # per-monitor and set in Settings -> Desktop Widgets (nothing shows
      # until a widget is added there).
      desktop_widgets.enabled = true;
      lockscreen_widgets.enabled = true;

      # Community plugins. Enabling one in the GUI only writes
      # ~/.local/state/noctalia/settings.toml, and that list kept going
      # missing after rebuilds - declared here it's part of config.toml's
      # baseline instead. Noctalia fetches a plugin from its community
      # source on first start if it isn't installed yet.
      plugins.enabled = [
        "kenn/keybind-cheatsheet"
        "thepunkoff/pomodoro"
        "noctalia/screen_recorder"     # needs gpu-screen-recorder + slurp (modules/desktop/niri.nix)
      ];

      # Topbar clock: weekday/date + time on one line.
      widget.clock.format = "{:%a %d %b - %H:%M}";

      # Bar widgets from the plugins above.
      widget.keybinds.type = "kenn/keybind-cheatsheet:keybinds";
      widget.pomodoro.type = "thepunkoff/pomodoro:widget";
      # Left click: start/stop recording (saved to ~/Videos/Recordings).
      widget.recorder.type = "noctalia/screen_recorder:recorder";
      # HEVC: every niri host hw-encodes it (kuro Meteor Lake, kimi
      # UHD 630, kepler 680M); AV1 isn't on kimi/kepler.
      # AAC over Opus so recordings play on phones/WhatsApp/editors.
      plugin_settings."noctalia/screen_recorder" = {
        video_codec = "hevc";
        audio_codec = "aac";
      };

      # Topbar layout.
      bar.default = {
        start  = [ "launcher" "workspaces" "keybinds" ];
        center = [ "pomodoro" "clock" "notifications" ];
        end    = [ "recorder" "caffeine" "network" "tray" "volume" "brightness" "battery" "session" ];
      };
      };
    in
    # lib.recursiveUpdate (not //) so optional blocks merge into nested keys
    # instead of clobbering them wholesale - `//` only merges top-level attrs.
      lib.recursiveUpdate settingsBase
          (lib.optionalAttrs osConfig.myDesktop.idle.enable {
            # Idle: lock, then blank, then suspend. (logind still handles lid
            # close; lockscreen.lock_before_suspend handles lock-on-suspend.)
            idle = {
              behavior_order = [ "lock" "screen-off" "suspend" ];
              behavior = {
                lock         = { timeout = 600;  action = "lock";             enabled = true; };   # 10 min (was 5, doubled 2026-12-03)
                "screen-off" = { timeout = 900;  action = "screen_off";       enabled = true; };   # 15 min
                suspend      = { timeout = 1800; action = "lock_and_suspend"; enabled = true; };   # 30 min
              };
            };
          });
  };

  # While >1 output is connected (docked / external displays), inhibit
  # idle via Noctalia caffeine; release it back to a single screen. Runs
  # as a niri child (spawn-at-startup) so it inherits $NIRI_SOCKET.
  # Edge-triggered so it doesn't fight a manual caffeine toggle.
  xdg.configFile."niri/scripts/idle-monitor.sh" = lib.mkIf osConfig.myDesktop.idle.enable {
    executable = true;
    text = ''
      #!${pkgs.runtimeShell}
      niri=${pkgs.niri}/bin/niri
      jq=${pkgs.jq}/bin/jq
      noctalia=${lib.getExe config.programs.noctalia.package}
      state="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/niri-idle-monitor.state"

      while :; do
        n=$("$niri" msg -j outputs 2>/dev/null | "$jq" 'length' 2>/dev/null || echo "")
        case "$n" in
          ""|*[!0-9]*) ;;   # no/garbled reading - skip this round
          *)
            if [ "$n" -gt 1 ]; then want=1; else want=0; fi
            if [ "$want" != "$(cat "$state" 2>/dev/null || echo x)" ]; then
              printf '%s' "$want" > "$state"
              if [ "$want" = 1 ]; then
                "$noctalia" msg caffeine-enable  >/dev/null 2>&1 || true
              else
                "$noctalia" msg caffeine-disable >/dev/null 2>&1 || true
              fi
            fi
            ;;
        esac
        sleep 20
      done
    '';
  };

  # Noctalia's wallpaper picker scans this folder. Seed it with the repo's
  # own wallpapers/ set on every rebuild, copying (not symlinking) so the
  # folder stays a normal writable directory the user/Noctalia can also
  # add to directly - only fills in files that are missing, never
  # overwrites or deletes, so local additions and re-picks survive.
  home.activation.seedWallpapers = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    mkdir -p "$HOME/Pictures/wallpapers"
    for f in ${wallpapersDir}/*; do
      dest="$HOME/Pictures/wallpapers/$(basename "$f")"
      [ -e "$dest" ] || $DRY_RUN_CMD cp $VERBOSE_ARG "$f" "$dest"
    done
  '';

  # ===========================================================================
  # App <-> Noctalia theme wiring
  # ===========================================================================
  #
  # Noctalia generates the themes; these connect specific apps to them.

  # niri: config.kdl (in dotfiles/) has `include "noctalia.kdl"`; make sure
  # the file exists so niri doesn't error on a missing include before
  # Noctalia first renders it.
  home.activation.niriNoctaliaPlaceholder =
    lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      $DRY_RUN_CMD mkdir -p "$HOME/.config/niri"
      [ -e "$HOME/.config/niri/noctalia.kdl" ] || \
        $DRY_RUN_CMD touch "$HOME/.config/niri/noctalia.kdl"
    '';

  # ghostty
  programs.ghostty.settings.theme = "noctalia";
  # Same for ghostty: a user who has never logged in has no Noctalia theme
  # yet, and the config's on-change check then fails the whole activation
  # ("theme noctalia not found" - sc on krugerrand, 2026-12-15). An empty
  # theme is valid; Noctalia overwrites it on first render.
  home.activation.ghosttyNoctaliaPlaceholder =
    lib.hm.dag.entryBetween [ "onFilesChange" ] [ "writeBoundary" ] ''
      $DRY_RUN_CMD mkdir -p "$HOME/.config/ghostty/themes"
      [ -e "$HOME/.config/ghostty/themes/noctalia" ] || \
        $DRY_RUN_CMD touch "$HOME/.config/ghostty/themes/noctalia"
    '';

  # Zen: Noctalia renders the zen_browser_* user templates (see
  # dotfiles/noctalia/templates.toml) into ~/.cache/noctalia/zen-browser/;
  # the profile just @imports them. @import has to come before any other
  # rule, hence mkBefore. toolkit.legacyUserProfileCustomizations.stylesheets
  # is already set by the zen module once userChrome is non-empty.
  programs.zen-browser.profiles.default = lib.mkIf config.myApps.zen-browser.enable {
    userChrome = lib.mkBefore ''
      @import "${config.xdg.cacheHome}/noctalia/zen-browser/zen-userChrome.css";
    '';
    userContent = lib.mkBefore ''
      @import "${config.xdg.cacheHome}/noctalia/zen-browser/zen-userContent.css";
      @import "${config.xdg.cacheHome}/noctalia/zen-browser/zen-nextcloud.css";
    '';
  };

  # (Kate's Noctalia colour-scheme sync was dropped with the move off Kate.)

  # qt6ct (only rewrites an existing conf; first run needs qt6ct launched once)
  home.activation.qt6ctNoctaliaTheme =
    lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      qt6ct_conf="$HOME/.config/qt6ct/qt6ct.conf"

      if [ -f "$qt6ct_conf" ]; then
        $DRY_RUN_CMD ${pkgs.gnused}/bin/sed \
          -i \
          -e "s|^color_scheme_path=.*|color_scheme_path=$HOME/.config/qt6ct/colors/noctalia.conf|" \
          -e "s|^standard_dialogs=.*|standard_dialogs=xdgdesktopportal|" \
          "$qt6ct_conf"
      fi
    '';

  # ===========================================================================
  # Tiling-WM app behaviour
  # ===========================================================================

  # No CSD min/max/close buttons under a tiling compositor.
  dconf.settings = {
    "org/gnome/desktop/wm/preferences" = {
      button-layout = ":";
    };

    # GTK fonts - previously undeclared, so each host had drifted to
    # whatever got set on it historically (kuro: DejaVu; krieger: Noto
    # Sans/Hack). Standardising on kuro's set here.
    "org/gnome/desktop/interface" = {
      font-name = "DejaVu Sans 12";
      document-font-name = "DejaVu Serif 11";
      monospace-font-name = "DejaVu Sans Mono 12";

      # Adwaita-Grey-Folders (defined above) - Inherits=Adwaita, so
      # everything except the folder icons is unchanged real Adwaita.
      # gtk.iconTheme wasn't used for this (gtk.enable is false -
      # Noctalia manages GTK theming its own way, didn't want to risk
      # that module's other side effects for one icon theme setting).
      icon-theme = "Adwaita-Grey-Folders";
    };
  };

  # Hide KDE System Settings from menus (not used on niri).
  xdg.dataFile."applications/systemsettings.desktop".text = ''
    [Desktop Entry]
    Type=Application
    Name=KDE System Settings
    NoDisplay=true
  '';

  xdg.dataFile."applications/kdesystemsettings.desktop".text = ''
    [Desktop Entry]
    Type=Application
    Name=KDE System Settings
    NoDisplay=true
  '';

  # ===========================================================================
  # Greeter wallpaper hook
  # ===========================================================================
  #
  # Fired by the Noctalia template engine on wallpaper/theme change (see
  # dotfiles/noctalia/templates.toml). Blurs + tints the current wallpaper
  # to match the lock screen's [lockscreen] blur_intensity / tint_intensity
  # / blurred_desktop, and writes /var/lib/greeter-wallpaper/login.png,
  # which noctalia-greeter reads on the next login. No rebuild needed.

  xdg.configFile."noctalia/hooks/greeter-blur.sh" = {
    executable = true;
    text = ''
      #!${pkgs.runtimeShell}
      set -euo pipefail

      wallpaper="''${1:-}"
      surface="''${2:-#000000}"
      # ''${3:-} is the theme mode; unused for now.

      out="/var/lib/greeter-wallpaper/login.png"
      res="2560x1440"
      blur_scale="20"   # ImageMagick sigma per unit of blur_intensity; tune to match

      magick="${pkgs.imagemagick}/bin/magick"
      yq="${pkgs.yq-go}/bin/yq"

      state_toml="''${XDG_STATE_HOME:-$HOME/.local/state}/noctalia/settings.toml"
      conf_toml="''${XDG_CONFIG_HOME:-$HOME/.config}/noctalia/settings.toml"

      [ -n "$wallpaper" ] && [ -r "$wallpaper" ] || exit 0
      [ -w "$(dirname "$out")" ] || exit 0

      read_key() {   # $1 = dotted key, $2 = default
        local f v
        for f in "$state_toml" "$conf_toml"; do
          [ -r "$f" ] || continue
          v=$("$yq" -p toml -oy -r ".$1" "$f" 2>/dev/null || true)
          if [ -n "$v" ] && [ "$v" != "null" ]; then printf '%s' "$v"; return; fi
        done
        printf '%s' "$2"
      }

      blurred=$(read_key 'lockscreen.blurred_desktop' 'false')
      bi=$(read_key 'lockscreen.blur_intensity' '0.5')
      ti=$(read_key 'lockscreen.tint_intensity' '0.3')

      if [ "$blurred" = "true" ]; then
        sigma=$(awk -v b="$bi" -v s="$blur_scale" 'BEGIN { printf "%.2f", b * s }')
      else
        sigma=0
      fi
      tint_pct=$(awk -v t="$ti" 'BEGIN { printf "%d", (t * 100) + 0.5 }')

      tmp=$(mktemp "$out.XXXXXX")
      trap 'rm -f "$tmp"' EXIT

      args=( "$wallpaper" -auto-orient -resize "$res^" -gravity center -extent "$res" )
      if awk -v s="$sigma" 'BEGIN { exit !(s + 0 > 0) }'; then
        args+=( -blur "0x$sigma" )
      fi
      args+=( -fill "$surface" -colorize "$tint_pct%" "png:$tmp" )

      "$magick" "''${args[@]}"
      chmod 0644 "$tmp"
      mv -f "$tmp" "$out"
    '';
  };

  # ===========================================================================
  # niri configuration (from dotfiles/)
  # ===========================================================================

  xdg.configFile = {
    "niri/animations.kdl".source                  = ../dotfiles/niri/animations.kdl;
    "niri/binds.kdl".source                       = ./users/${config.home.username}/niri/binds.kdl;
    "niri/config.kdl".source                      = ../dotfiles/niri/config.kdl;
    "niri/cursor.kdl".source                      = ../dotfiles/niri/cursor.kdl;
    "niri/debug.kdl".source                       = ../hosts/${osConfig.networking.hostName}/niri/debug.kdl;
    "niri/decorations.kdl".source                 = ../dotfiles/niri/decorations.kdl;
    "niri/input.kdl".source                       = ../hosts/${osConfig.networking.hostName}/niri/input.kdl;
    "niri/layout.kdl".source                      = ../dotfiles/niri/layout.kdl;
    "niri/spawn-at-startup.kdl".source            = ../dotfiles/niri/spawn-at-startup.kdl;
    "niri/window-rules.kdl".source                = ../dotfiles/niri/window-rules.kdl;
    "niri/output.kdl".source                      = ../hosts/${osConfig.networking.hostName}/niri/output.kdl;

    "noctalia/templates.toml".source              = ../dotfiles/noctalia/templates.toml;
    "noctalia/templates/oh-my-posh.json".source   = ../dotfiles/noctalia/templates/oh-my-posh.json;
    "noctalia/templates/f3d-color.json".source    = ../dotfiles/noctalia/templates/f3d-color.json;
    "noctalia/templates/zen-nextcloud.css".source = ../dotfiles/noctalia/templates/zen-nextcloud.css;

    # Zen Browser templates, pinned from github:noctalia-dev/community-templates
    # (zen-browser/) - bump the rev and both hashes together.
    "noctalia/templates/zen-userChrome.css".source = pkgs.fetchurl {
      url = "https://raw.githubusercontent.com/noctalia-dev/community-templates/75dfd0b449e11dc2d6cc1eca96ff4681d07d9c79/zen-browser/zen-userChrome.css";
      hash = "sha256-ruDrwSsVCU0yDDRtNJ5A8dsTIKuLbVeKyZSabm8CbUA=";
    };
    "noctalia/templates/zen-userContent.css".source = pkgs.fetchurl {
      url = "https://raw.githubusercontent.com/noctalia-dev/community-templates/75dfd0b449e11dc2d6cc1eca96ff4681d07d9c79/zen-browser/zen-userContent.css";
      hash = "sha256-dMlYPj9WgFZw64Bh0r7sE3n/StfMy8FCNhyQmZSG9BI=";
    };
    # VS Code (NoctaliaTheme extension, see modules/apps-user/vscode.nix) -
    # same repo and rev.
    "noctalia/templates/vscode.json".source = pkgs.fetchurl {
      url = "https://raw.githubusercontent.com/noctalia-dev/community-templates/75dfd0b449e11dc2d6cc1eca96ff4681d07d9c79/vscode/vscode.json";
      hash = "sha256-+ttwrR5teOo4vIth6oumaC/zbCI8xWCYN7uilzAebC8=";
    };
  };
}
