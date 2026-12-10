# ../../modules/apps-user/office.nix
{ config, pkgs, lib, ... }:

{
  options.myApps.office.enable =
    lib.mkEnableOption "OnlyOffice";

  # ----------------------
  # Packages
  # ----------------------
  config = lib.mkIf config.myApps.office.enable {
    home.packages = with pkgs; [
      onlyoffice-desktopeditors
    ];

    # Two settings in ONLYOFFICE's own config file, which the app rewrites on
    # exit (so it can't be a read-only Home Manager file - patch it instead):
    #  - titlebar=system: its custom frame has a ~30px transparent shadow
    #    margin, which under niri made the window look inset in its column
    #  - "usegpu": true (inside the base64 JSON "appdata" blob): hardware-
    #    accelerated rendering (smoother scrolling/zoom)
    # Only touches an existing file (created on ONLYOFFICE's first run, so a
    # fresh machine gets these on the next rebuild); everything else in it
    # (theme, scaling, printer...) is left alone. If ONLYOFFICE is open during
    # the rebuild it may write the old values back on exit - rebuild again.
    home.activation.onlyofficeSettings = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      c="${config.xdg.configHome}/onlyoffice/DesktopEditors.conf"
      if [ -f "$c" ]; then
        if ${pkgs.gnugrep}/bin/grep -q '^titlebar=' "$c"; then
          run ${pkgs.gnused}/bin/sed -i 's/^titlebar=.*/titlebar=system/' "$c"
        else
          run ${pkgs.gnused}/bin/sed -i '/^\[General\]/a titlebar=system' "$c"
        fi
        b64=$(${pkgs.gnused}/bin/sed -n 's/^appdata="\{0,1\}@ByteArray(\([A-Za-z0-9+/=]*\)).*/\1/p' "$c")
        if [ -n "$b64" ]; then
          new=$(printf '%s' "$b64" | ${pkgs.coreutils}/bin/base64 -d \
                | ${pkgs.jq}/bin/jq -c '.usegpu = true' | ${pkgs.coreutils}/bin/base64 -w0)
          if [ -n "$new" ] && [ "$new" != "$b64" ]; then
            run ${pkgs.gnused}/bin/sed -i "s|@ByteArray($b64)|@ByteArray($new)|" "$c"
          fi
        fi
      fi
    '';
  };
}
