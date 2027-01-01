# ../../hosts/kraken/gowa.nix
#
# GOWA (go-whatsapp-web-multidevice, 2026-12-28): a WhatsApp "linked device" with a REST API,
# for SkyRostarr's roster messages by WhatsApp (after each sync, to whoever has a number in its
# settings). Unofficial - WhatsApp Web's protocol through whatsmeow, against WhatsApp's
# terms: a number can get banned, so a SEPARATE prepaid number, never the personal one.
#
# Loopback only (127.0.0.1:3020), basic auth (secrets/gowa-env.age: APP_BASIC_AUTH=user:pass),
# no web UI (gowa would fetch its HTML from GitHub at run time), no MCP endpoint, no media
# downloads. One device, id "skyroster" (kept from before the SkyRostarr name: a new id = pairing again); the name the phone shows under linked devices: "SkyRostarr".
#
#   sudo gowa pair 351XXXXXXXXX     link: prints an 8-character code -> on the phone, WhatsApp >
#                                   Linked devices > Link a device > "Link with phone number instead"
#   sudo gowa status                connected / logged in
#   sudo gowa send 351XXXXXXXXX "text"   a test message
#   sudo gowa logout                unlink
#   journalctl -u gowa ; state (session keys, sqlite): /var/lib/gowa
#
# The phone with the number has to come online now and then (WhatsApp drops linked devices of a
# phone that has been away for a long time).
#
# Incoming messages (2027-01-01): GOWA posts them, signed (secrets/skyrostarr-wahook.age:
# WHATSAPP_WEBHOOK_SECRET=<hex>), to SkyRostarr's loopback listener (skyrostarr.nix,
# skyrostarr-wahook) - a colleague sends "JAN 27" and gets that month's team roster as a PDF.
{ config, lib, pkgs, ... }:

let
  port = "3020";
  gowa = pkgs.buildGoModule rec {
    pname = "gowa";
    version = "10.11.0";
    src = pkgs.fetchFromGitHub {
      owner = "aldinokemal";
      repo = "go-whatsapp-web-multidevice";
      rev = "v${version}";
      hash = "sha256-UTqlZsXXb81WnVQFYkJtbOZ+FvlATPacJMW1w5AsOH8=";
    };
    modRoot = "src";
    vendorHash = "sha256-Ce2gBSkAweAyHAomeirvrCnWdlb9P1FDlUyf+j7z8Ww=";
    subPackages = [ "." ];          # the server; the voip bundle helper is for its Docker image only
    ldflags = [ "-s" "-w" ];
    doCheck = false;                # the suite wants network and docker
    postInstall = "mv $out/bin/go-whatsapp-web-multidevice $out/bin/gowa";
    meta.mainProgram = "gowa";
  };
  ctl = pkgs.writeShellScriptBin "gowa" ''
    set -euo pipefail
    auth=$(sed -n 's/^APP_BASIC_AUTH=//p' ${config.age.secrets.gowa-env.path})
    api() { ${pkgs.curl}/bin/curl -sS --fail-with-body -u "$auth" -H "X-Device-Id: skyroster" \
              -H "Content-Type: application/json" "http://127.0.0.1:${port}$@"; echo; }
    case "''${1:-status}" in
      pair)   [ -n "''${2:-}" ] || { echo "usage: gowa pair <number, country code first, digits only>"; exit 2; }
              api /devices -X POST -d '{"device_id":"skyroster"}' >/dev/null 2>&1 || true   # exists already: fine
              api /devices/skyroster/login/code -X POST -d "{\"phone\":\"$2\"}" ;;
      status) api /devices/skyroster/status ;;
      send)   [ -n "''${3:-}" ] || { echo "usage: gowa send <number> <text>"; exit 2; }
              api /send/message -X POST -d "$(${pkgs.jq}/bin/jq -n --arg p "$2" --arg m "$3" '{phone: $p, message: $m}')" ;;
      logout) api /devices/skyroster/logout -X POST ;;
      *)      echo "gowa pair <number> | status | send <number> <text> | logout"; exit 2 ;;
    esac
  '';

  # Hourly (user 2026-12-29): is the linked device still logged in? WhatsApp drops it without the
  # service noticing (it keeps running, just without a session), and the daily summary would only
  # fail at 20:10 on a day with something to send. ONE ntfy when it goes, one when it's back - no
  # reminders (user 2026-12-29); the state file remembers which was sent last. GOWA not answering
  # (restarting, down) changes nothing here: the gowa unit's own failure alert covers that.
  check = pkgs.writeShellScript "gowa-check" ''
    set -uo pipefail
    export PATH=${lib.makeBinPath [ pkgs.coreutils pkgs.curl pkgs.jq pkgs.gnused ]}:/run/current-system/sw/bin
    f=/var/lib/gowa-check/last
    auth=$(sed -n 's/^APP_BASIC_AUTH=//p' ${config.age.secrets.gowa-env.path})
    if ! r=$(curl -sS --max-time 20 -u "$auth" -H "X-Device-Id: skyroster" "http://127.0.0.1:${port}/devices/skyroster/status"); then
      echo "GOWA not answering - nothing decided"; exit 0
    fi
    case "$(jq -r '.results.is_logged_in' <<<"$r" 2>/dev/null)" in   # not // : it treats false as missing
      true)  now=ok ;;
      false) now=down ;;
      *)     echo "unexpected answer: $r"; exit 0 ;;
    esac
    last=$(cat "$f" 2>/dev/null || echo ok)
    echo "logged in: $now (last notified: $last)"
    [ "$now" = "$last" ] && exit 0
    if [ "$now" = down ]; then
      printf '%s\n' \
        "O dispositivo SkyRostarr perdeu a sessao no WhatsApp: os resumos por WhatsApp nao vao ser enviados." \
        "Para voltar a ligar: sudo gowa pair <numero> e, no telemovel desse numero," \
        "WhatsApp > Dispositivos ligados > Ligar um dispositivo > Ligar com numero de telefone." \
        | ntfy-send "WhatsApp desligado (GOWA)" high warning
    else
      echo "O dispositivo SkyRostarr voltou a ter sessao no WhatsApp." \
        | ntfy-send "WhatsApp ligado de novo (GOWA)" default white_check_mark
    fi && echo "$now" > "$f"
  '';
in
{
  age.secrets.gowa-env.file = ../../secrets/gowa-env.age;   # root 0400: APP_BASIC_AUTH=user:pass

  environment.systemPackages = [ ctl ];

  systemd.services.gowa = {
    description = "GOWA - WhatsApp linked device with a REST API (loopback only)";
    wantedBy = [ "multi-user.target" ];
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    restartTriggers = [ (builtins.hashFile "sha256" ../../secrets/gowa-env.age)
                        (builtins.hashFile "sha256" ../../secrets/skyrostarr-wahook.age) ];
    serviceConfig = {
      ExecStart = lib.concatStringsSep " " [
        "${gowa}/bin/gowa rest"
        "--host 127.0.0.1 --port ${port}"
        "--os SkyRostarr"                  # the name under Linked devices on the phone
        "--ui-enabled=false --mcp-enabled=false"
        "--auto-download-media=false --auto-reject-call=true"
        "--timezone Europe/Lisbon"
        # incoming messages only, to SkyRostarr's listener (its secret: WHATSAPP_WEBHOOK_SECRET below)
        "--webhook http://127.0.0.1:8098/wa --webhook-events message"
      ];
      EnvironmentFile = [ config.age.secrets.gowa-env.path config.age.secrets.skyrostarr-wahook.path ];
      # its own spacing of sends (less like a spam bot). Lists count UTC days from pairing, the last
      # value repeats: a new number warms up (one message a day per colleague with changes, ~35 at most)
      Environment = [
        "WHATSAPP_SEND_PACING_ENABLED=true"
        "WHATSAPP_SEND_PACING_PER_MINUTE=6"
        "WHATSAPP_SEND_PACING_DAILY_LIMITS=25,25,30,50"   # 25 the first days: own layout tests count too
        "WHATSAPP_SEND_PACING_NEW_CHAT_LIMITS=5,10,15,25,40"   # first message to someone new
      ];
      # relative paths (statics/, storages/whatsapp.db) live in the state dir
      WorkingDirectory = "/var/lib/gowa";
      StateDirectory = "gowa";
      StateDirectoryMode = "0700";
      DynamicUser = true;
      Restart = "on-failure";
      RestartSec = "30s";
      NoNewPrivileges = true;
      PrivateTmp = true;
      PrivateDevices = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" ];
      RestrictNamespaces = true;
      LockPersonality = true;
      CapabilityBoundingSet = "";
      SystemCallArchitectures = "native";
    };
  };

  myServices.alerts.failureUnits = lib.mkIf config.myServices.alerts.enable [ "gowa" ];

  # the hourly session check above (root: it reads the basic-auth secret and the ntfy topic)
  systemd.services.gowa-check = lib.mkIf config.myServices.alerts.enable {
    description = "GOWA: is the WhatsApp linked device still logged in (one ntfy per change)";
    after = [ "gowa.service" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = check;
      StateDirectory = "gowa-check";
      StateDirectoryMode = "0700";
      PrivateTmp = true;
      ProtectHome = true;
    };
  };
  systemd.timers.gowa-check = lib.mkIf config.myServices.alerts.enable {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = "hourly"; RandomizedDelaySec = "5min"; Persistent = true; };
  };
}
