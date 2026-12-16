# ../../hosts/kraken/whisper.nix
#
# Whisper speech-to-text on kraken's GPU (2026-12-16) - for transcribing the
# trading courses (/srv/trading) for later study. A batch job, not a service:
#
#   sudo whisper-batch "/srv/trading/<course folder>"
#     -> every video below it gets <name>.en.srt (subtitles; a Plex library
#        shows them) and <name>.en.txt (plain text) next to it
#   journalctl -fu "whisper-batch@*"           progress (duration, speed)
#   sudo systemctl stop "whisper-batch@*"      stop; restarting resumes
#
# - whisper.cpp with CUDA (nixpkgs, binary cache - nothing compiles),
#   model large-v3-turbo + Silero VAD (no invented text over silence/title
#   cards), language fixed to English, an initial prompt with the course
#   jargon so terms like Bund/BTP/HFT/spoofing come out spelled right.
# - Resumable: a video with both outputs is skipped; outputs are written
#   under a temp name and moved into place only when complete.
# - Runs as zp:users, so transcripts aren't root-owned in the shares.
# - GPU: Strata (hosts/kraken/strata.nix) holds 15 of the 16 GB, so a batch
#   stops it and its socket (Conflicts=) - ONLYOFFICE/Nextcloud AI is
#   unavailable while a batch runs - and re-arms the socket afterwards.
# - Ad hoc: `whisper-cli -m $WHISPER_MODEL ...` (WHISPER_MODEL/WHISPER_VAD set).
{ config, lib, pkgs, ... }:

let
  whisper = pkgs.whisper-cpp.override { cudaSupport = true; };
  model = pkgs.fetchurl {
    url = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo.bin";
    hash = "sha256-H8cPd0046xaZk6w5Huo1fvR8iHV+9y7llDh5t+jivGk=";
  };
  vad = pkgs.fetchurl {
    url = "https://huggingface.co/ggml-org/whisper-vad/resolve/main/ggml-silero-v5.1.2.bin";
    hash = "sha256-KZQNmNQrkfvQXOSJ8+z3xy8KQvAn5IdZGaKPtMBOos8=";
  };
  work = "/mnt/scratch/whisper";        # temp audio (NVMe)
  prompt = "Axia Futures order flow trading course: price ladder, DOM, MD Trader, TT platform, "
    + "Bund, Bobl, Schatz, BTP, ECB, NFP, PMI, OPEC, HFT, algos, spoofing, layering, flipping, "
    + "absorption, iceberg orders, bid, offer, front-running, momentum, delta, footprint.";

  batch = pkgs.writeShellScript "whisper-batch" ''
    set -u
    PATH=${lib.makeBinPath [ pkgs.coreutils pkgs.findutils pkgs.ffmpeg-headless whisper pkgs.gawk ]}
    root="$1"
    [ -d "$root" ] || { echo "not a directory: $root"; exit 1; }
    mkdir -p ${work}
    total=0; done_=0; skipped=0; failed=0
    while IFS= read -r -d "" f; do
      total=$((total + 1))
      base="''${f%.*}"
      # -e, not -s: a video without speech has an empty transcript - still done
      if [ -e "$base.en.srt" ] && [ -e "$base.en.txt" ]; then skipped=$((skipped + 1)); continue; fi
      # no audio stream at all (silent screen recordings): done, empty transcript
      if [ -z "$(ffprobe -v error -select_streams a -show_entries stream=index -of csv=p=0 "$f")" ]; then
        : > "$base.en.srt"; : > "$base.en.txt"; done_=$((done_ + 1))
        echo "ok  no audio track (empty transcript): ''${f#$root/}"; continue
      fi
      tmp=$(mktemp -d ${work}/job.XXXXXX)
      start=$(date +%s)
      dur=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$f" | cut -d. -f1)
      if ffmpeg -nostdin -v error -i "$f" -vn -ac 1 -ar 16000 -c:a pcm_s16le "$tmp/a.wav" \
         && whisper-cli -m ${model} -l en --vad -vm ${vad} -t 8 \
              --prompt ${lib.escapeShellArg prompt} -osrt -otxt -of "$tmp/out" -f "$tmp/a.wav" >"$tmp/log" 2>&1 \
         && [ -e "$tmp/out.srt" ]; then
        mv "$tmp/out.srt" "$base.en.srt.part" && mv "$base.en.srt.part" "$base.en.srt"
        mv "$tmp/out.txt" "$base.en.txt.part" && mv "$base.en.txt.part" "$base.en.txt"
        el=$(( $(date +%s) - start ))
        done_=$((done_ + 1))
        echo "ok  ''${dur:-?}s audio in ''${el}s ($(awk -v d="''${dur:-0}" -v e="$el" 'BEGIN{ if (e > 0) printf "%.0fx", d / e }')): ''${f#$root/}"
      else
        failed=$((failed + 1))
        echo "FAILED: ''${f#$root/}"; tail -3 "$tmp/log"
      fi
      rm -rf "$tmp"
    done < <(find "$root" -type f \( -iname '*.mp4' -o -iname '*.mkv' -o -iname '*.mov' -o -iname '*.avi' \
                -o -iname '*.m4v' -o -iname '*.webm' -o -iname '*.wmv' -o -iname '*.mp3' -o -iname '*.m4a' \) -print0 | sort -z)
    echo "done: $total videos, $done_ transcribed now, $skipped already done, $failed failed"
  '';

  # `sudo whisper-batch <dir>`: start the batch unit for that directory
  starter = pkgs.writeShellScriptBin "whisper-batch" ''
    [ $# -eq 1 ] || { echo "usage: sudo whisper-batch <directory>"; exit 1; }
    d=$(${pkgs.coreutils}/bin/realpath -e "$1") || exit 1
    u="whisper-batch@$(${config.systemd.package}/bin/systemd-escape --path "$d").service"
    ${config.systemd.package}/bin/systemctl start --no-block "$u" && echo "started $u - follow: journalctl -fu '$u'"
  '';
in
{
  environment.systemPackages = [ whisper starter ];
  environment.variables = { WHISPER_MODEL = "${model}"; WHISPER_VAD = "${vad}"; };

  systemd.tmpfiles.rules = [ "d ${work} 0755 zp users -" ];

  systemd.services."whisper-batch@" = {
    description = "Whisper transcription of %f";
    conflicts = [ "strata-proxy.socket" "strata-proxy.service" "podman-strata.service" ];
    after = [ "strata-proxy.socket" "strata-proxy.service" "podman-strata.service" ];
    unitConfig.RequiresMountsFor = [ work "%f" ];
    serviceConfig = {
      Type = "exec";
      User = "zp";
      Group = "users";
      ExecStart = "${batch} %f";
      # Re-arm Strata only when the LAST batch ends: the socket conflicts with
      # every batch, so starting it while others run stops them (2026-12-16:
      # the first of four finished and took the other three down). --no-block:
      # a blocking start from this unit's own stop step waits for itself.
      ExecStopPost = "+${pkgs.writeShellScript "whisper-rearm-strata" ''
        s=${config.systemd.package}/bin/systemctl
        $s list-units --plain --no-legend --state=active,activating 'whisper-batch@*' | ${pkgs.gnugrep}/bin/grep -q . \
          || $s start --no-block strata-proxy.socket
      ''}";
      Nice = 10;
      IOSchedulingClass = "idle";
    };
  };
}
