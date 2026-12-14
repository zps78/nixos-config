# ../../hosts/kraken/strata.nix
#
# Strata (github.com/Niko1221/Strata): local LLM server, OpenAI-compatible
# at http://kraken:8091/v1 (Anthropic-compatible at the root), for
# ONLYOFFICE's AI plugin and FreeCAD. Model: Qwen4-35B-A3B, ISTA's
# GSQ-RCO IQ3_XXS build (15.5 GB, ~14 GB on the GPU, ~100% of BF16 on
# ISTA's tests) - fits the 4060 Ti whole (2026-12-14).
#
# On demand, like the disk spin-down: it holds ~14 of the GPU's 16 GB, which
# Plex transcoding, Immich ML and kraken's games also want. So
#   - strata-proxy.socket listens on :8091 (LAN + tailnet; never the tunnel)
#   - the first connection starts strata-proxy.service, which pulls in the
#     container and waits until it reports healthy (first request: model
#     load, ~1-2 min; the very first start downloads ~37 GB)
#   - systemd-socket-proxyd exits after 30 min without connections, and
#     the container (StopWhenUnneeded) stops with it, freeing the GPU.
# API key: Strata generates one into /data on first start; show it with
#   sudo podman exec strata strata launch --show-key --preset docker
{ config, lib, pkgs, ... }:

let
  port = 8091;            # public (LAN/tailnet) - the socket
  innerPort = 8092;       # 127.0.0.1 only - the container
  corsPort = 8093;        # 127.0.0.1 only - nginx adding CORS headers (below)
  dataDir = "/mnt/scratch/strata";   # NVMe: the engine reads model files while running
  unit = "${config.virtualisation.oci-containers.backend}-strata";
  podman = lib.getExe config.virtualisation.podman.package;

  waitHealthy = pkgs.writeShellScript "strata-wait-healthy" ''
    # the image's HEALTHCHECK turns "healthy" once the model is loaded
    for i in $(seq 1 900); do
      s=$(${podman} inspect --format '{{.State.Health.Status}}' strata 2>/dev/null)
      [ "$s" = healthy ] && exit 0
      sleep 2
    done
    echo "strata not healthy after 30 min (last: $s)" >&2; exit 1
  '';
in
{
  virtualisation.oci-containers.containers.strata = {
    image = "ghcr.io/niko1221/strata:0.2.29-cuda13";
    autoStart = false;
    ports = [ "127.0.0.1:${toString innerPort}:8080" ];
    volumes = [ "${dataDir}:/data" ];
    environment = {
      FAMILY = "qwen4-35b-a3b";
      MODEL = "GSQ-RCO-IQ3_XXS";
      CONTEXT = "64k";      # ~0.6 GB of chat memory; leaves room on the card
      VISION = "off";
      TZ = config.time.timeZone;
    };
    extraOptions = [
      "--device=nvidia.com/gpu=all"
      "--ulimit=memlock=-1:-1"
      "--shm-size=2g"
      "--stop-timeout=120"
      # no --memory limit: Strata plans from the whole machine's RAM
    ];
  };

  systemd.tmpfiles.rules = [ "d ${dataDir} 0755 root root -" ];

  systemd.services.${unit} = {
    unitConfig = {
      RequiresMountsFor = [ dataDir ];
      StopWhenUnneeded = true;      # stops when strata-proxy exits (idle)
    };
    # (start timeout: oci-containers sets 0 = none; strata-proxy's wait bounds it)
  };

  systemd.sockets.strata-proxy = {
    description = "Strata LLM API (starts the model on first use)";
    wantedBy = [ "sockets.target" ];
    listenStreams = [ (toString port) ];
  };

  systemd.services.strata-proxy = {
    description = "Strata LLM API proxy (stops the model after 30 min idle)";
    requires = [ "${unit}.service" ];
    after = [ "${unit}.service" ];
    serviceConfig = {
      ExecStartPre = waitHealthy;
      ExecStart = "${config.systemd.package}/lib/systemd/systemd-socket-proxyd --exit-idle-time=30min 127.0.0.1:${toString corsPort}";
      TimeoutStartSec = "31min";
      PrivateTmp = true;
    };
  };

  # CORS: ONLYOFFICE's AI plugin calls the API from the browser, and Strata's
  # server answers preflights with a bare 204 (no Access-Control-* headers),
  # so the browser would block it. nginx in between adds them; the API key
  # is still required on every real request.
  services.nginx.virtualHosts.strata-cors = {
    listen = [ { addr = "127.0.0.1"; port = corsPort; } ];
    locations."/" = {
      proxyPass = "http://127.0.0.1:${toString innerPort}";
      extraConfig = ''
        proxy_hide_header Access-Control-Allow-Origin;
        add_header Access-Control-Allow-Origin $http_origin always;
        add_header Access-Control-Allow-Methods "GET, POST, OPTIONS" always;
        # whatever the client asks for: the OpenAI JS SDK (ONLYOFFICE AI Tools) adds x-stainless-* headers
        add_header Access-Control-Allow-Headers $http_access_control_request_headers always;
        add_header Access-Control-Max-Age 86400 always;
        add_header Vary Origin always;
        if ($request_method = OPTIONS) { return 204; }
        proxy_buffering off;              # streamed answers (SSE)
        proxy_read_timeout 15m;
        client_max_body_size 50m;
      '';
    };
  };

  networking.firewall.interfaces.enp4s0.allowedTCPPorts = [ port ];   # tailscale0 is trusted already
}
