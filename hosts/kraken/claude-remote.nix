# ../../hosts/kraken/claude-remote.nix
#
# Claude Code on kraken, driven from elsewhere (2027-01-01): `claude remote-control`
# as a service, so kraken is always there in the Claude app / claude.ai/code to start and
# steer sessions. They run here, as zp, in ~/zp-hq (private home repo: shared rules + notes,
# points at the other repos). Outbound HTTPS only - no port,
# no tunnel route. Transcripts are kept by Anthropic while it's connected.
#
# Once, over SSH, before the service first runs (it waits for the login file and the clone):
#   clone zp-hq to ~/zp-hq     own deploy key, write access to that repo only
#   cd ~/zp-hq
#   claude auth login            full claude.ai login; setup-token / API keys don't work here
#   claude remote-control        answer y to trusting the folder and enabling it, wait for
#                                "Ready", then Ctrl+C
#   sudo systemctl start claude-remote
#
#   journalctl -u claude-remote
#   sudo systemctl restart claude-remote    after a claude-code update (not done by a switch:
#                                           that would kill the sessions, even the one rebuilding)
#
# Whoever controls the claude.ai account gets a zp shell here. Default permission mode:
# anything risky asks in the app first. sudo still wants zp's password, so sessions
# can't rebuild or restart services on their own - on purpose.
{ config, lib, pkgs, ... }:

let
  home = config.users.users.zp.home;
in
{
  # the CLI itself (+ skill pack), only for zp on kraken - server.nix is shared with kimi
  home-manager.users.zp = {
    imports = [ ../../modules/apps-user/claude-code.nix ];
    myApps.claude-code.enable = true;
  };

  systemd.services.claude-remote = {
    description = "Claude Code Remote Control (sessions from the Claude app)";
    wantedBy = [ "multi-user.target" ];
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    unitConfig.ConditionPathExists = [   # not logged in / not cloned yet: skip, don't fail
      "${home}/.claude/.credentials.json"
      "${home}/zp-hq/.git"
    ];
    startLimitIntervalSec = 0;      # keep trying through long outages
    restartIfChanged = false;       # see above
    # the same tools as in zp's SSH shell, sudo wrapper included
    environment.PATH = lib.mkForce "/run/wrappers/bin:/etc/profiles/per-user/zp/bin:/run/current-system/sw/bin";
    serviceConfig = {
      User = "zp";
      WorkingDirectory = "${home}/zp-hq";
      ExecStart = "${pkgs.claude-code}/bin/claude remote-control --name kraken --spawn same-dir --no-create-session-in-dir --permission-mode default";
      # no session opened in advance: zp-hq is pulled when a session starts, so one left
      # waiting for days would have old notes
      KillSignal = "SIGINT";        # = Ctrl+C, its documented stop
      Restart = "always";           # it exits by itself after ~10 min without internet
      RestartSec = 60;
    };
  };

  myServices.alerts.failureUnits = lib.mkIf config.myServices.alerts.enable [ "claude-remote" ];
}
