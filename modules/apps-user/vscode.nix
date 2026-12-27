# ../../modules/apps-user/vscode.nix
{ config, pkgs, lib, osConfig, ... }:

let
  niri = osConfig.myDesktop.stack == "niri";

  # Noctalia renders its "vscode" template here on every wallpaper/theme
  # change (user template vscode_theme, dotfiles/noctalia/templates.toml).
  noctaliaThemeFile = "${config.xdg.cacheHome}/noctalia/vscode/NoctaliaTheme-color-theme.json";

  # The NoctaliaTheme extension (Open VSX) with its theme file swapped for a
  # link to Noctalia's output. The community template writes straight into
  # ~/.vscode/extensions/noctalia.noctaliatheme-0.0.5/, which doesn't exist
  # when Home Manager installs the extension (read-only store copy under
  # another folder name), so we render elsewhere and link to it. The
  # extension sets "_watch": true, so VS Code reloads the theme when the
  # file changes. Selected by managedSettings below. The template file
  # itself is pinned in home/niri.nix.
  noctaliaTheme = pkgs.vscode-utils.buildVscodeExtension {
    pname = "noctaliatheme";
    version = "0.0.5";
    src = pkgs.fetchurl {
      url = "https://open-vsx.org/api/Noctalia/noctaliatheme/0.0.5/file/Noctalia.noctaliatheme-0.0.5.vsix";
      hash = "sha256-aTSk3yYkBw5GrD0CbRL2wo3SlBffzBTDe1pZoZa1URQ=";
    };
    vscodeExtPublisher = "Noctalia";
    vscodeExtName = "noctaliatheme";
    vscodeExtUniqueId = "noctalia.noctaliatheme";
    postInstall = ''
      ln -sf ${noctaliaThemeFile} \
        "$out/$installPrefix/themes/NoctaliaTheme-color-theme.json"
    '';
  };
in
{
  options.myApps.vscode.enable =
    lib.mkEnableOption "Visual Studio Code (Microsoft build, unfree)";

  options.myApps.vscode.zoomLevel = lib.mkOption {
    type = lib.types.nullOr lib.types.number;
    default = null;
    example = 1;
    description = "window.zoomLevel written into settings.json on rebuild (each step is 1.2x; 1 = 120%). null leaves it alone.";
  };

  config = let
    managedSettings =
      lib.optionalAttrs (config.myApps.vscode.zoomLevel != null)
        { "window.zoomLevel" = config.myApps.vscode.zoomLevel; }
      # Noctalia's colours on niri; elsewhere VS Code's default theme.
      // lib.optionalAttrs niri { "workbench.colorTheme" = "NoctaliaTheme"; };
  in lib.mkIf config.myApps.vscode.enable {
    programs.vscode =
      let
        customExtensions = [
          (pkgs.vscode-utils.buildVscodeExtension {
            pname = "kdl";
            version = "2.1.3";
            src = pkgs.fetchurl {
              url = "https://open-vsx.org/api/v1hz/kdl/2.1.3/file/v1hz.kdl-2.1.3.vsix";
              hash = "sha256-i5J4hXU3cOnFiPS+LZ0fIwwQo7hV0dueF0cPXUv25z0=";
            };
            vscodeExtPublisher = "v1hz";
            vscodeExtName = "kdl";
            vscodeExtUniqueId = "v1hz.kdl";
          })
        ] ++ lib.optional niri noctaliaTheme;
      in {
        enable = true;
        # Electron only finds the Secret Service on desktops it recognises
        # (GNOME, KDE...); on niri it asks for "weaker encryption" instead.
        # gnome-keyring runs on niri (modules/desktop/niri.nix). A flag, not
        # argvSettings: VS Code writes its own keys into ~/.vscode/argv.json.
        package = pkgs.vscode.override {
          commandLineArgs = "--password-store=gnome-libsecret";
        };
        profiles.default.extensions =
          (with pkgs.vscode-extensions; [
            esbenp.prettier-vscode
            jeff-hykin.better-nix-syntax
          ])
        # Claude Code in the editor, for users who have the CLI (same
        # nixpkgs release; it also loads the skill pack from ~/.claude/skills).
        ++ lib.optional config.myApps.claude-code.enable pkgs.vscode-extensions.anthropic.claude-code
        ++ customExtensions;
      };

    # A few keys (zoom, theme) set without owning settings.json:
    # programs.vscode.userSettings would make the whole file read-only, so
    # VS Code couldn't save any setting. This merges these keys into the live
    # file and leaves the rest alone; a change made in VS Code lasts until the
    # next rebuild. jq can't parse JSON with comments - then it warns and
    # skips. VS Code applies a changed value at once if it's open.
    home.activation.vscodeSettings = lib.mkIf (managedSettings != { })
      (lib.hm.dag.entryAfter [ "writeBoundary" ] ''
        s="${config.xdg.configHome}/Code/User/settings.json"
        run mkdir -p "$(dirname "$s")"
        [ -e "$s" ] || run sh -c "echo {} > \"$s\""
        if [ -L "$s" ]; then
          warnEcho "vscodeSettings: $s is a link (managed elsewhere), not touched"
        elif new=$(${pkgs.jq}/bin/jq --indent 4 --argjson m ${lib.escapeShellArg (builtins.toJSON managedSettings)} '. + $m' "$s"); then
          if [ "$new" != "$(cat "$s")" ]; then
            run sh -c 'printf "%s\n" "$1" > "$2"' _ "$new" "$s"
          fi
        else
          warnEcho "vscodeSettings: $s isn't plain JSON (comments?), settings not set"
        fi
      '');
  };
}
