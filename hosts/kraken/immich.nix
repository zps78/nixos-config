# ../../hosts/kraken/immich.nix
#
# Immich, native (2026-11-29) - karma's library, which came over 1:1 on
# vault/photos (/srv/photos: upload/ = originals, thumbs/, encoded-video/,
# profile/, backups/ = Immich's own nightly database dumps).
#
# Same version as karma's container (3.4.2), so its last database dump
# restores as is. The dump stores every path as /photos/... (karma's
# container mount); Immich 3.x notices the new media location at startup
# and rewrites them itself ("Detected a change to media location").
#
# Runs as media:users like the files (database role "media" too, so
# postgres' peer login works). Shared PostgreSQL with Nextcloud: the module
# adds the vchord/pgvector extensions there (one postgres restart).
#
# restored = false: database + redis + machine learning are set up, but the
# server does not start - so no empty Immich is reachable before the dump is
# in. After the restore, flip it to true.
{ config, lib, pkgs, ... }:

let
  restored = true;    # 2026-11-29: dump from karma 11-26 02:00 restored (43004 assets)
in
{
  services.immich = {
    enable = true;
    user = "media";
    group = "users";
    mediaLocation = "/srv/photos";
    host = "0.0.0.0";
    port = 2283;
    # database "immich", role "media" (Immich logs in over the socket as its
    # system user). The module's createDB insists on role name = database
    # name, so the two are created below instead; its extension setup
    # (vchord, pgvector, earthdistance...) still runs.
    database.user = "media";
    database.createDB = false;
    # video transcoding on the RTX 4060 Ti (karma's setting was Intel QSV -
    # switch it to NVENC in Administration -> Video transcoding)
    accelerationDevices = null;
    environment = {
      TZ = config.time.timeZone;
      LD_LIBRARY_PATH = "/run/opengl-driver/lib";   # NVIDIA's libcuda/libnvidia-encode for ffmpeg
    };
    machine-learning.enable = true;                 # CPU; faces + smart search for new photos (old ones are in the dump)
  };

  services.postgresql = {
    ensureDatabases = [ "immich" ];
    ensureUsers = [ { name = "media"; ensureClauses.login = true; } ];
  };
  systemd.services.postgresql-setup.serviceConfig.ExecStartPost = lib.mkAfter [
    "${lib.getExe' config.services.postgresql.package "psql"} -d postgres -c \"ALTER DATABASE immich OWNER TO media\""
  ];

  systemd.services.immich-server = {
    unitConfig.RequiresMountsFor = [ "/srv/photos" ];
    path = [ pkgs.restic ];                         # Immich 3.x Backups (FUTO "Yucca") - the official image ships it, nixpkgs not
    wantedBy = lib.mkIf (!restored) (lib.mkForce [ ]);
  };

  # LAN; the tailnet is trusted anyway (phone app away from home)
  networking.firewall.interfaces.enp4s0.allowedTCPPorts = [ 2283 ];
}
