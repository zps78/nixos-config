# ../../hosts/kraken/family-calendar-sync.nix
#
# Family calendar two-way sync (2026-12-20): the Nextcloud calendar the school bot writes
# (eschooling-sync.nix; slug + Google calendar id in its private config) <-> the shared
# Google family calendar, every 10 minutes, with vdirsyncer through Google's CalDAV.
# Events made by hand on either side are copied across and otherwise left alone; on a
# conflict Nextcloud wins. After each sync `eschool.py colors` gives the bot's events
# their colour in Google (its CalDAV drops COLOR).
#
#   sudo systemctl start family-calendar-sync ; journalctl -u family-calendar-sync
#   state: /var/lib/family-calendar-sync (google-token.json = the sign-in, status/)
#
# Google sign-in: OAuth "Desktop app" client in secrets/vdirsyncer-google-client.age; the
# token (with its refresh token) was made once on a machine with a browser and copied to
# the state dir - without it the unit is skipped. Revoke at myaccount.google.com ->
# Security -> Third-party access.
#
# vdirsyncer is patched to ignore COLOR when comparing items: Google drops it, and the
# bot writes its events in exactly Google's shape otherwise (see to_ics in eschool.py),
# so a copy coming back from Google hashes the same and doesn't bounce back.
{ config, lib, pkgs, ... }:

let
  state = "/var/lib/family-calendar-sync";
  vdirsyncer = pkgs.vdirsyncer.overridePythonAttrs (o: {
    postPatch = (o.postPatch or "") + ''
      substituteInPlace vdirsyncer/vobject.py --replace-fail '"DTSTAMP",' '"DTSTAMP", "COLOR",'
    '';
    doCheck = false;
  });
  run = pkgs.writeShellScript "family-calendar-sync" ''
    set -uo pipefail
    export PATH=${lib.makeBinPath [ pkgs.coreutils pkgs.jq vdirsyncer ]}
    C=$CREDENTIALS_DIRECTORY R=$RUNTIME_DIRECTORY S=${state}

    sync_all() (
      set -e
      nccal=$(jq -r '.calendar // "school"' "$C/config")
      gcal=$(jq -r '.google.calendar_id // empty' "$C/config")
      [ -n "$gcal" ] || { echo "no google.calendar_id in the private config"; exit 1; }
      cid=$(jq -r .installed.client_id "$C/google-client")
      csec=$(jq -r .installed.client_secret "$C/google-client")
      umask 077
      # generated at run time: the calendar id and client secret stay out of the store
      cat > "$R/config" <<EOF
    [general]
    status_path = "$S/status/"

    [pair family]
    a = "nextcloud"
    b = "google"
    collections = [["family", "$nccal", "$gcal"]]
    conflict_resolution = "a wins"

    [storage nextcloud]
    type = "caldav"
    url = "$NEXTCLOUD_URL/remote.php/dav/"
    username = "$NEXTCLOUD_USER"
    password.fetch = ["command", "cat", "$C/nextcloud"]

    [storage google]
    type = "google_calendar"
    token_file = "$S/google-token.json"
    client_id = "$cid"
    client_secret = "$csec"
    EOF
      vdirsyncer -c "$R/config" discover family </dev/null   # never creates calendars: no one to say yes
      rc=0
      vdirsyncer -c "$R/config" sync family || rc=$?     # per-item errors (e.g. Google 403 rate limits) -> 1
      ${pkgs.python3}/bin/python3 -I ${./eschooling-sync/eschool.py} colors   # colour what did get across
      exit $rc
    )

    # Google/Nextcloud hiccups: alert (unit failure) only after 2 h of failed runs
    # (not `if sync_all`: bash ignores set -e inside a function used as a condition)
    failing=$S/failing-since
    sync_all
    if [ $? -eq 0 ]; then rm -f "$failing"; exit 0; fi
    now=$(date +%s)
    [ -f "$failing" ] || echo "$now" > "$failing"
    since=$(cat "$failing")
    if [ $((now - since)) -ge 7200 ]; then
      echo "sync failing for $(( (now - since) / 60 )) min"; exit 1
    fi
    echo "sync failed; retrying next run"
  '';
in
{
  age.secrets.vdirsyncer-google-client.file = ../../secrets/vdirsyncer-google-client.age;   # root 0400

  systemd.services.family-calendar-sync = {
    description = "Family calendar: Nextcloud <-> Google two-way sync";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    unitConfig.ConditionPathExists = "${state}/google-token.json";   # not signed in yet: skip
    restartIfChanged = false;                                        # a long first sync must not hang a rebuild
    environment = {
      NEXTCLOUD_URL = "https://${config.myServices.nextcloud.hostName}";
      NEXTCLOUD_USER = "zp";
      ESCHOOL_STATE = "/var/lib/eschooling-sync";                      # colors: the bot's events (read only)
      GOOGLE_TOKEN_FILE = "${state}/google-token.json";
      HOME = state;
    };
    serviceConfig = {
      Type = "oneshot";
      ExecStart = run;
      StateDirectory = "family-calendar-sync";
      StateDirectoryMode = "0700";
      RuntimeDirectory = "family-calendar-sync";
      RuntimeDirectoryMode = "0700";
      LoadCredential = [
        "config:${config.age.secrets.eschooling-config.path}"
        "nextcloud:${config.age.secrets.skyroster-nextcloud.path}"
        "google-client:${config.age.secrets.vdirsyncer-google-client.path}"
      ];
      TimeoutStartSec = "30min";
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
    };
  };

  systemd.timers.family-calendar-sync = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = "*:0/10"; RandomizedDelaySec = "1min"; };
  };

  myServices.alerts.failureUnits = lib.mkIf config.myServices.alerts.enable [ "family-calendar-sync" ];
}
