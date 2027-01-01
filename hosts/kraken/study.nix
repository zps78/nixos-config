# ../../hosts/kraken/study.nix
#
# Study material from video courses (2027-01-01; before: loose scripts in ~zp):
#
#   sudo study-course "/srv/trading/<course>" ...    up to 4 courses
#     Whisper transcripts -> English subtitles -> <video>.summary.md
#     -> <video>.slides.pptx/.pdf -> "00 Study Index.md/.pdf" per course
#   journalctl -fu "study-course@*" -u "whisper-batch@*"     progress
#   sudo systemctl stop "study-course@*"                     stop
#   sudo study-rename <plan.tsv> [--go]                      bulk rename, see study/rename.sh
#
# - Resumable: every stage skips what exists; run it again to continue, or
#   delete a file to have it made again. The index is always rewritten.
# - Everything local: Whisper (whisper.nix), then Strata (strata.nix). Only one
#   fits on the GPU and a Whisper batch stops Strata, so the unit first waits
#   for all batches to end, and neither starter starts while a study run is on.
# - Runs as zp; the Strata key is root-only and comes in as a credential.
# - Stages: study/*.py (common.py = Strata client, settings from the environment).
{ config, lib, pkgs, ... }:

let
  root = "/srv/trading";
  work = "/mnt/scratch/study";      # cached overviews, title list, temp files
  systemctl = "${config.systemd.package}/bin/systemctl";

  python = pkgs.python3.withPackages (p: [ p.python-pptx p.markdown p.weasyprint ]);
  fonts = pkgs.makeFontsConf { fontDirectories = [ pkgs.dejavu_fonts ]; };

  # one course; needs STRATA_API_KEY or the unit's credential
  pipeline = pkgs.writeShellApplication {
    name = "study-pipeline";
    runtimeInputs = [ python pkgs.ffmpeg-headless pkgs.libreoffice pkgs.util-linux pkgs.coreutils ];
    text = ''
      course=$1
      export STUDY_ROOT="''${STUDY_ROOT:-${root}}" STUDY_WORK="''${STUDY_WORK:-${work}}" FONTCONFIG_FILE=${fonts}
      if [ -n "''${CREDENTIALS_DIRECTORY:-}" ]; then STRATA_API_KEY=$(cat "$CREDENTIALS_DIRECTORY/strata-key"); export STRATA_API_KEY; fi
      exec 9>"$STUDY_WORK/lock"; flock 9        # several courses: one after the other
      failed=0
      for stage in translate summaries decks index; do
        echo "== $stage"
        # a second pass picks up what failed in the first
        python3 ${./study}/$stage.py "$course" || python3 ${./study}/$stage.py "$course" || { failed=1; echo "== $stage: incomplete"; }
      done
      if [ $failed = 1 ]; then echo "some items failed - run study-course again to retry them"; exit 1; fi
      echo "study material complete"
    '';
  };

  waitForGpu = pkgs.writeShellScript "study-wait-for-gpu" ''
    PATH=${lib.makeBinPath [ pkgs.coreutils pkgs.gnugrep ]}
    echo "waiting for the Whisper batches to finish"
    while ${systemctl} list-units --plain --no-legend --state=active,activating,deactivating,reloading 'whisper-batch@*' | grep -q .; do sleep 15; done
    for _ in $(seq 60); do ${systemctl} -q is-active strata-proxy.socket && exit 0; sleep 5; done
    echo "strata-proxy.socket did not come back"; exit 1
  '';

  starter = pkgs.writeShellScriptBin "study-course" ''
    set -u
    PATH=${lib.makeBinPath [ pkgs.coreutils pkgs.gnugrep config.systemd.package ]}
    [ "$(id -u)" = 0 ] && [ $# -ge 1 ] && [ $# -le 4 ] || { echo 'usage: sudo study-course "${root}/<course>" ... (up to 4)'; exit 1; }
    if systemctl list-units --plain --no-legend --state=active,activating,deactivating 'study-course@*' | grep -q .; then
      echo "a study run is already on - wait for it, or: sudo systemctl stop 'study-course@*'"; exit 1
    fi
    w=(); s=()
    for a in "$@"; do
      d=$(realpath -e -- "$a") || exit 1
      case "$d" in ${root}/*) ;; *) echo "not under ${root}: $d"; exit 1 ;; esac
      [ -d "$d" ] || { echo "not a directory: $d"; exit 1; }
      e=$(systemd-escape --path -- "$d"); w+=("whisper-batch@$e.service"); s+=("study-course@$e.service")
    done
    # blocking: the batches must be running before the study units look for them
    systemctl start "''${w[@]}" && systemctl start --no-block "''${s[@]}" \
      && echo "started - follow: journalctl -fu 'study-course@*' -u 'whisper-batch@*'"
  '';

  rename = pkgs.writeShellApplication {
    name = "study-rename";
    runtimeInputs = [ pkgs.coreutils pkgs.gnugrep pkgs.util-linux config.boot.zfs.package ];
    text = builtins.readFile ./study/rename.sh;
  };
in
{
  environment.systemPackages = [ starter rename ];

  systemd.tmpfiles.rules = [
    "d ${work} 0755 zp users -"
    # what the old scripts had cached (copied once, only if not there yet)
    "C ${work}/overviews.json 0644 zp users - /mnt/scratch/axia-summaries/overviews.json"
    "C ${work}/titles.tsv 0644 zp users - /mnt/scratch/axia-summaries/titles.tsv"
  ];

  systemd.services."study-course@" = {
    description = "Study material for %f";
    restartIfChanged = false;       # hours long; a rebuild must not restart it
    unitConfig.RequiresMountsFor = [ work "%f" ];
    serviceConfig = {
      Type = "exec";
      User = "zp";
      Group = "users";
      LoadCredential = "strata-key:/mnt/scratch/strata/state/api-key";
      ExecStartPre = waitForGpu;
      ExecStart = "${lib.getExe pipeline} %f";
      TimeoutStartSec = "infinity";   # the wait for Whisper counts as starting
      Nice = 10;
      IOSchedulingClass = "idle";
      PrivateTmp = true;
      NoNewPrivileges = true;
    };
  };
}
