# ../../home/mime.nix
#
# Default-application associations. App-specific blocks are gated on the
# matching myApps.*.enable so a user who hasn't enabled an app never gets
# a default handler pointing at a missing .desktop file. The GTK app
# block below (nautilus/papers/loupe/file-roller/foliate, installed by
# home/niri.nix) is gated on osConfig.myDesktop.stack instead, since those
# apps have no myApps.*.enable of their own - always-on for every niri
# host, not something meant to vary per user.
{ config, lib, osConfig, ... }:

let
  app = config.myApps;
  isNiri = osConfig.myDesktop.stack == "niri";

  loupe = "org.gnome.Loupe.desktop";
  papers = "org.gnome.Papers.desktop";
  foliate = "com.github.johnfactotum.Foliate.desktop";
  fileRoller = "org.gnome.FileRoller.desktop";
  nautilus = "org.gnome.Nautilus.desktop";
  darktable = "org.darktable.darktable.desktop";
  zed = "dev.zed.Zed.desktop";
  vscode = "code.desktop";
  zen = "zen-beta.desktop";
  office = "onlyoffice-desktopeditors.desktop";
  mpv = "mpv.desktop";
  iptvnator = "iptvnator.desktop";
  # f3d's MimeType coverage is split across one .desktop file per plugin
  # (all Name=F3D, but distinct ids) rather than one f3d.desktop claiming
  # everything - confirmed against its installed share/applications/.
  f3dAssimp = "f3d-plugin-assimp.desktop"; # 3mf (+fbx/dae/dxf/off/x)
  f3dNative = "f3d-plugin-native.desktop"; # stl (+obj/ply/gltf/vtk/...)
  f3dOcct = "f3d-plugin-occt.desktop"; # step/brep/iges

  forEach = handler: types: lib.genAttrs types (_: handler);

  textTypes = [
    "text/plain" "text/markdown" "text/x-nix" "text/xml"
    "application/toml" "application/vnd.kdl"
  ];
in
{
  options.myApps.defaultBrowser = lib.mkOption {
    type = lib.types.nullOr (lib.types.enum [ "brave" "zen-browser" ]);
    default = null;
    description = "Browser for http(s)/html links; null falls back to the first enabled one (zen-browser, then brave).";
  };

  config.xdg.mimeApps = {
    enable = true;

    defaultApplications = lib.mkMerge [

      # ----- GNOME-ecosystem app set (niri + gnome) -----
      # Replaces the old dolphin-era KDE set. papers (GTK4/libadwaita,
      # evince's successor - nixpkgs now ships both, but GNOME upstream
      # has moved on) covers pdf plus every comic-book format okular did,
      # plus djvu - but unlike evince it drops postscript/eps/dvi/xps
      # support entirely (confirmed via its buildInputs: no ghostscript,
      # no libspectre, no texlive-bin, no libgxps), and it drops
      # epub/mobi same as evince did, hence foliate picking those up
      # separately. Verified each app's real MimeType coverage against
      # its own .desktop file rather than assuming.

      (lib.mkIf isNiri (forEach loupe [
        "image/jpeg" "image/png" "image/gif" "image/webp" "image/avif"
        "image/heic" "image/bmp" "image/tiff" "image/svg+xml" "image/jxl"
      ]))

      (lib.mkIf isNiri {
        "application/pdf"                    = papers;
        "application/x-cbz"                  = papers;
        "application/x-cbr"                  = papers;
        "application/x-cbt"                  = papers;
        "application/x-cb7"                  = papers;
        "image/vnd.djvu"                     = papers;

        "application/epub+zip"               = foliate;
        "application/x-mobipocket-ebook"     = foliate;
        "application/vnd.amazon.mobi8-ebook" = foliate;

        "application/zip"                    = fileRoller;
        "application/x-tar"                  = fileRoller;
        "application/x-compressed-tar"       = fileRoller;
        "application/x-7z-compressed"        = fileRoller;
        "application/vnd.rar"                = fileRoller;

        "inode/directory"                    = nautilus;
      })

      # ----- RAW photographs -----

      (lib.mkIf app.darktable.enable (forEach darktable [
        "image/x-adobe-dng" "image/x-canon-cr2" "image/x-canon-cr3"
        "image/x-canon-crw" "image/x-nikon-nef" "image/x-nikon-nrw"
        "image/x-olympus-orf" "image/x-panasonic-rw" "image/x-panasonic-rw2"
        "image/x-pentax-pef" "image/x-sony-arw" "image/x-sony-sr2"
        "image/x-sony-srf"
      ]))

      # ----- text / code -----

      # VS Code where it's enabled, else Zed (Zed stays an "Open With"
      # entry, see associations.added below).
      (let editor = if app.vscode.enable then vscode
                    else if app.zed.enable then zed
                    else null;
      in lib.mkIf (editor != null) (forEach editor textTypes))

      # vscode:// links (GitHub sign-in hands back through one). Zen passes
      # them to the system default, so without this they went nowhere.
      (lib.mkIf app.vscode.enable {
        "x-scheme-handler/vscode" = "code-url-handler.desktop";
      })

      # ----- web -----
      # myApps.defaultBrowser picks one explicitly. Left null, this falls
      # back through whichever browser is actually enabled, rather than
      # hardcoding one - a user with e.g. brave disabled still ends up
      # with a real default instead of no association at all. In the
      # fallback Zen is checked first, so it wins on every host that
      # has it enabled, even where brave is also installed.
      (let
        desktopFile = {
          brave       = "brave-browser.desktop";
          zen-browser = zen;
        };
        defaultBrowser =
          if      app.defaultBrowser != null then desktopFile.${app.defaultBrowser}
          else if app.zen-browser.enable     then desktopFile.zen-browser
          else if app.brave.enable           then desktopFile.brave
          else null;
      in lib.mkIf (defaultBrowser != null) (forEach defaultBrowser [
        "text/html" "x-scheme-handler/http" "x-scheme-handler/https"
        "x-scheme-handler/about" "x-scheme-handler/unknown"
      ]))

      # ----- office documents -----

      (lib.mkIf app.office.enable (forEach office [
        "application/msword"
        "application/msword-template"
        "application/vnd.ms-word.document.macroEnabled.12"
        "application/vnd.ms-word.template.macroEnabled.12"
        "application/vnd.ms-excel"
        "application/vnd.ms-excel.sheet.macroEnabled.12"
        "application/vnd.ms-excel.sheet.binary.macroEnabled.12"
        "application/vnd.ms-excel.template.macroEnabled.12"
        "application/vnd.ms-powerpoint"
        "application/vnd.ms-powerpoint.presentation.macroEnabled.12"
        "application/vnd.ms-powerpoint.slideshow.macroEnabled.12"
        "application/vnd.ms-powerpoint.template.macroEnabled.12"
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        "application/vnd.openxmlformats-officedocument.wordprocessingml.template"
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        "application/vnd.openxmlformats-officedocument.spreadsheetml.template"
        "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        "application/vnd.openxmlformats-officedocument.presentationml.slideshow"
        "application/vnd.openxmlformats-officedocument.presentationml.template"
        "application/vnd.oasis.opendocument.text"
        "application/vnd.oasis.opendocument.text-template"
        "application/vnd.oasis.opendocument.spreadsheet"
        "application/vnd.oasis.opendocument.spreadsheet-template"
        "application/vnd.oasis.opendocument.presentation"
        "application/vnd.oasis.opendocument.presentation-template"
        "text/csv"
        "text/tab-separated-values"
        "application/rtf"
      ]))

      # ----- audio / video -----

      (lib.mkIf app.mpv.enable (forEach mpv [
        "audio/mpeg" "audio/mp4" "audio/m4a" "audio/flac" "audio/ogg"
        "audio/wav" "audio/x-wav" "audio/aac" "audio/opus" "audio/ac3"
        "audio/eac3" "audio/webm"
        "video/mp4" "video/x-matroska" "video/mkv" "video/webm"
        "video/mpeg" "video/avi" "video/x-avi" "video/x-msvideo"
        "video/quicktime" "video/x-flv" "video/x-ms-wmv" "video/ogg"
        "video/3gp"
      ]))

      # ----- IPTV / playlists -----

      (lib.mkIf app.iptvnator.enable (forEach iptvnator [
        "application/x-mpegurl" "application/vnd.apple.mpegurl"
        "audio/mpegurl" "audio/x-mpegurl"
      ]))

      # ----- 3D models -----
      # bambu-studio's .desktop also claims these (plus obj/amf/its own
      # bambustudio:// scheme, left to it since f3d has no equivalent),
      # but f3d is the preferred viewer for anything that's just a model
      # to look at rather than something headed for the printer.

      (lib.mkIf app.f3d.enable {
        "model/3mf"                      = f3dAssimp;
        "application/vnd.ms-3mfdocument" = f3dAssimp;
        "model/stl"                      = f3dNative;
        "model/step"                     = f3dOcct;
        "application/vnd.step"           = f3dOcct;
      })
    ];

    # Extra "Open With" entries next to the default. A .desktop file's own
    # MimeType only lands it in the full app list; GTK/Nautilus offer an
    # app up front only once it's an added association.
    associations.added = lib.mkMerge [
      (lib.mkIf app.pdfarranger.enable {
        "application/pdf" = [ "com.github.jeromerobert.pdfarranger.desktop" ];
      })
      (lib.mkIf (app.vscode.enable && app.zed.enable) (forEach [ zed ] textTypes))
    ];
  };
}
