# ../../hosts/kraken/strata.nix
#
# Strata (github.com/Niko1221/Strata): local LLM server, OpenAI-compatible
# at http://kraken:8091/v1 (Anthropic-compatible at the root), for
# ONLYOFFICE's AI plugin and FreeCAD. Model: Qwen4-35B-A3B, GSQ-RCO
# IQ3_XXS (15.5 GB, ~15 of the 4060 Ti's 16 GB) - since 2027-01-01 SC117's
# abliterated (fewer refusals) edit of ISTA's file, same size and speed.
# It is a third party's edit, so check answers that matter.
#   - strata-model.service downloads it once (pinned hash) into ownDir
#   - Strata still lists it as qwen4-35b-a3b-gsq-rco-iq3_xxs (it runs as that
#     build), so Nextcloud, ONLYOFFICE and FreeCAD need no change
#   - Strata re-checks a file that isn't ISTA's on every start: ~30 s more
#   - back to ISTA's: abliterated = false below, rebuild, done
#
# On demand, like the disk spin-down: it holds ~14 of the GPU's 16 GB, which
# Plex transcoding, Immich ML and kraken's games also want. So
#   - strata-proxy.socket listens on :8091 (LAN + tailnet; never the tunnel)
#   - the first connection starts strata-proxy.service, which pulls in the
#     container and waits until it reports healthy (first request: model
#     load, ~2 min; the very first start downloads the model)
#   - systemd-socket-proxyd exits after 30 min without connections, and
#     the container (StopWhenUnneeded) stops with it, freeing the GPU.
# API key: Strata generates one into /data on first start; show it with
#   sudo podman exec strata strata launch --show-key --preset docker
{ config, lib, pkgs, options, ... }:

let
  port = 8091;            # public (LAN/tailnet) - the socket
  innerPort = 8092;       # 127.0.0.1 only - the container
  corsPort = 8093;        # 127.0.0.1 only - nginx adding CORS headers (below)
  dataDir = "/mnt/scratch/strata";   # NVMe: the engine reads model files while running
  unit = "${config.virtualisation.oci-containers.backend}-strata";
  podman = lib.getExe config.virtualisation.podman.package;

  # true: SC117's abliterated model; false: ISTA's original (Strata's own copy).
  abliterated = true;
  # Where the abliterated one lives, under dataDir (= /data in the container).
  ownDir = "own-models/qwen4-abliterated";
  modelId = "qwen4-35b-a3b-gsq-rco-iq3_xxs";   # Strata's name for it, either way
  hf = "https://huggingface.co";
  modelUrl = "${hf}/SC117/Qwen4-35B-A3B-abliterated-GSQ-RCO-GGUF/resolve/7537e20826ed866147741384cc10877f89b8198f/Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-abliterated-00001-of-00002.gguf";
  modelSha = "8c10000e08a4c97def0fdddf0aeda3bb9c801c832eb256d56aee03c0b5e4b4f3";
  # The n-gram table every build needs next to it (21.8 GB, unmodified).
  tableUrl = "${hf}/ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF/resolve/5b8788d17dd22efd7ba0b78c05ac2d02ce35a121/ngram/Qwen4-35B-A3B-ngram-Q8_0.gguf";
  tableSha = "537fac733dd303202d4d13e517fd27eb0726b4e6452a45ae6540fa5db067ba0e";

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
    } // lib.optionalAttrs abliterated {
      MODEL_PATH = "/data/${ownDir}";   # our own files instead of ISTA's download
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

  # Before every container start: download the model if it isn't there yet, and
  # clean up after a switch. Pulled in by the container alone, so a rebuild
  # never waits for the download.
  systemd.services.strata-model = {
    description = "Strata's model files (download once, clean up after a switch)";
    requiredBy = [ "${unit}.service" ];
    before = [ "${unit}.service" ];
    unitConfig.RequiresMountsFor = [ dataDir ];
    path = [ pkgs.curl pkgs.coreutils ];
    serviceConfig = {
      Type = "oneshot";
      TimeoutStartSec = "infinity";
    };
    script = ''
      # After a switch Strata would go on with its saved run settings, which
      # name the other model's files. Its pack and prepared files go too: it
      # recognises a model by its first and last MiB, the same in both, so it
      # wouldn't notice they came from the other one. It makes them again in
      # about a minute.
      want=${if abliterated then modelSha else "ista"}
      active=${dataDir}/active-model
      if [ "$(cat $active 2>/dev/null)" != "$want" ]; then
        echo "model changed: removing what Strata prepared from the previous one"
        rm -rf ${dataDir}/install/strata-${modelId}.json \
               ${dataDir}/Strata-data/packs/${modelId} \
               ${dataDir}/Strata-data/models/qwen4-35b-a3b/prepared
        echo "$want" > $active
      fi
    '' + lib.optionalString abliterated ''
      mkdir -p ${dataDir}/${ownDir}
      cd ${dataDir}/${ownDir}

      fetch() {   # name url sha256
        [ -e "$1" ] && return 0
        echo "downloading $1"
        curl -fsSL --retry 5 --retry-all-errors -C - -o "$1.download" "$2"
        if ! echo "$3  $1.download" | sha256sum -c -; then
          rm -f "$1.download"
          echo "wrong checksum - deleted, the next start downloads it again" >&2
          exit 1
        fi
        mv "$1.download" "$1"
      }

      # Strata looks for ISTA's file names.
      fetch Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-00001-of-00002.gguf ${modelUrl} ${modelSha}

      # The table is byte for byte the one Strata downloaded for ISTA's build
      # (under Unsloth's name): use that copy if it's there.
      table=Qwen4-35B-A3B-UD-Q6_K_XL-00002-of-00002.gguf
      have=../../Strata-data/models/qwen4-35b-a3b/$table
      if [ ! -e "$table" ] && [ -e "$have" ]; then ln -sfn "$have" "$table"; fi
      fetch "$table" ${tableUrl} ${tableSha}
    '';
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

  # gixy origins: reflecting $http_origin is the point of strata-cors (any
  # page using the API from a browser); 127.0.0.1-only, API key still
  # required. Defaults kept: a definition here replaces the option default.
  services.nginx.checkConfig.skips =
    options.services.nginx.checkConfig.skips.default ++ [ "origins" ];

  networking.firewall.interfaces.enp4s0.allowedTCPPorts = [ port ];   # tailscale0 is trusted already

  # ── Nextcloud Assistant on Strata (2026-12-14) ──────────────────────────
  # integration_openai (nixpkgs) is the OpenAI-compatible provider; the
  # Assistant UI isn't in nixpkgs, so it comes from the app store, pinned.
  # Nextcloud calls Strata from this machine (127.0.0.1:8091 - the same
  # socket, so the model still starts on demand and stops after 30 min).
  # Only text generation + translation: Strata has no image/speech models,
  # and nothing here runs by itself (no background summaries).
  myServices.nextcloud.apps = [ "integration_openai" ];
  services.nextcloud.extraApps.assistant = pkgs.fetchNextcloudApp {
    url = "https://github.com/nextcloud-releases/assistant/releases/download/v4.2.0/assistant-v4.2.0.tar.gz";
    hash = "sha256-8ZhWEvPX9tABdv/ECq8FgkyK5YTHJG1GCncdwYD+3f4=";
    license = "agpl3Plus";
  };

  systemd.services.nextcloud-strata-config = {
    description = "Point Nextcloud's OpenAI integration at Strata";
    after = [ "nextcloud-setup.service" ];
    requires = [ "nextcloud-setup.service" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig.Type = "oneshot";
    # root: the key file is root-only (Strata writes it on its first start)
    script = ''
      occ=${config.services.nextcloud.occ}/bin/nextcloud-occ
      set_() { $occ config:app:set integration_openai "$1" --value="$2" --lazy >/dev/null; }
      key=${dataDir}/state/api-key
      if [ -s "$key" ]; then
        $occ config:app:set integration_openai api_key --value="$(cat $key)" --sensitive --lazy >/dev/null
      else
        echo "no Strata key yet ($key) - start Strata once, then restart this unit"
      fi
      set_ url "http://127.0.0.1:${toString port}/v1"
      set_ service_name "Strata on kraken (Qwen4)"
      set_ default_completion_model_id "${modelId}"
      set_ request_timeout 600              # first request after idle waits for the model load
      set_ max_tokens 8000                  # Qwen4 thinks first; 1000 gives empty answers
      set_ llm_extra_params '{"reasoning_effort":"low"}'
      set_ chat_endpoint_enabled 1
      set_ llm_provider_enabled 1
      set_ translation_provider_enabled 1
      for p in t2i_provider_enabled stt_provider_enabled tts_provider_enabled \
               multimodal_image_enabled multimodal_audio_enabled multimodal_video_enabled multimodal_document_enabled; do
        set_ "$p" 0
      done
    '';
  };

  # Assistant tasks otherwise wait for the 5-minute cron; a worker picks
  # them up at once (Nextcloud's recommended setup for AI task processing).
  systemd.services.nextcloud-ai-worker = {
    description = "Nextcloud AI task worker";
    after = [ "nextcloud-setup.service" ];
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      User = "nextcloud";
      ExecStart = "${config.services.nextcloud.occ}/bin/nextcloud-occ background-job:worker -t 60 'OC\\TaskProcessing\\SynchronousBackgroundJob'";
      Restart = "always";
      RestartSec = 5;
    };
  };
}
