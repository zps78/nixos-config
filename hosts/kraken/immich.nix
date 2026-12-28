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
  cudaPkgs = import pkgs.path {
    inherit (pkgs.stdenv.hostPlatform) system;
    # cudaCapabilities: kraken's RTX 4060 Ti is 8.9. The default is every
    # supported arch (75..121, 10 of them), and CUDA isn't on cache.nixos.org,
    # so onnxruntime's flash-attention kernels compiled ~10x over (2+ h after
    # the 2026-12-26 flake update). A different GPU needs its value here.
    config = { allowUnfree = true; cudaSupport = true; cudaCapabilities = [ "8.9" ]; };
    overlays = [
      (final: prev: {
        # onnxruntime 1.32's CUDA provider (contrib_ops/cuda/moe/qmoe_offload.cc)
        # includes nvtx3/nvToolsExt.h, and nixpkgs' recipe doesn't have
        # cudaPackages.nvtx (2026-12-28). Header-only; harmless once nixpkgs adds it.
        # Its CUDA postFixup also runs remove-references-to without having
        # removeReferencesTo in nativeBuildInputs - same fate.
        onnxruntime = prev.onnxruntime.overrideAttrs (old: {
          buildInputs = (old.buildInputs or [ ]) ++ [ final.cudaPackages.nvtx ];
          nativeBuildInputs = (old.nativeBuildInputs or [ ]) ++ [ final.removeReferencesTo ];
        });
        # torch is only a test input of onnx-ir, onnxscript and safetensors (immich-ml deps); with
        # cudaSupport the tests alone meant a multi-hour CUDA torch build.
        pythonPackagesExtensions = prev.pythonPackagesExtensions ++ [
          (pyfinal: pyprev: {
            onnx-ir = pyprev.onnx-ir.overridePythonAttrs { doCheck = false; };
            onnxscript = pyprev.onnxscript.overridePythonAttrs { doCheck = false; };
            safetensors = pyprev.safetensors.overridePythonAttrs { doCheck = false; };
          })
        ];
      })
    ];
  };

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

  # ── machine learning on the RTX 4060 Ti (2026-11-30) ─────────────────
  # nixpkgs' immich-ml is CPU-only (CUDA is unfree, not on cache.nixos.org).
  # The NixOS CUDA team's cache has it prebuilt with CUDA onnxruntime for
  # this nixpkgs revision when evaluated exactly like this (a separate
  # nixpkgs instance with cudaSupport, used for nothing else). Key checked
  # against the cache's signatures 2026-11-30 (a wrong key was rejected).
  # After a flake update the cache may lag - then onnxruntime builds locally
  # (hours) once.
  # Idle: models unload after 5 min (MACHINE_LEARNING_MODEL_TTL), so no
  # VRAM/compute is held while Steam/Sunshine use the GPU.
  nix.settings = {
    substituters = [ "https://cache.nixos-cuda.org" ];
    trusted-public-keys = [ "cache.nixos-cuda.org:74DUi4Ye579gUqzH4ziL9IyiJBlDpMRn9MBN8oNan9M=" ];
  };
  systemd.services.immich-machine-learning = {
    environment.LD_LIBRARY_PATH = "/run/opengl-driver/lib";   # NVIDIA's libcuda
    serviceConfig.ExecStart = lib.mkForce (lib.getExe cudaPkgs.immich-machine-learning);
  };

  systemd.services.immich-server = {
    unitConfig.RequiresMountsFor = [ "/srv/photos" ];
    path = [ pkgs.restic ];                         # Immich 3.x Backups (FUTO "Yucca") - the official image ships it, nixpkgs not
    wantedBy = lib.mkIf (!restored) (lib.mkForce [ ]);
  };

  # LAN; the tailnet is trusted anyway (phone app away from home)
  networking.firewall.interfaces.enp4s0.allowedTCPPorts = [ 2283 ];
}
