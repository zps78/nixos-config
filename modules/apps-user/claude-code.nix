# ../../modules/apps-user/claude-code.nix
{ config, pkgs, lib, inputs, ... }:

{
  options.myApps.claude-code.enable =
    lib.mkEnableOption "Claude Code CLI";

  config = lib.mkIf config.myApps.claude-code.enable {
    home.packages = with pkgs; [
      claude-code
      python3          # for Claude's scripts and edits (stdlib only; extra packages: nix shell)
    ];

    # Matt Pocock's skill pack (flake input mattpocock-skills; update with
    # `nix flake update mattpocock-skills`). A plugin folder under
    # ~/.claude/skills/ loads as <name>@skills-dir in the CLI and the IDE
    # extensions, so its skills are namespaced (mattpocock-skills:tdd ...)
    # and his code-review doesn't shadow the built-in /code-review. Only the
    # skills listed in its plugin.json load. A link into the store: the rest
    # of ~/.claude/skills stays yours.
    home.file.".claude/skills/mattpocock-skills".source = inputs.mattpocock-skills;
  };
}
