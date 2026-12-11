# ../../modules/apps-user/proton-bridge.nix
#
# Proton Mail Bridge: local IMAP/SMTP (127.0.0.1 only) in front of Proton, so
# a normal mail client (Thunderbird) can be used. Decrypted mail is served to
# this machine only. Runs headless as a user service; the Proton login is kept
# in the Secret Service (gnome-keyring on niri).
#
# First login, by hand (only one Bridge may run at a time):
#   systemctl --user stop protonmail-bridge
#   protonmail-bridge --cli      ->  login, then info (the IMAP/SMTP password), exit
#   systemctl --user start protonmail-bridge
{ config, lib, ... }:

{
  options.myApps.proton-bridge.enable =
    lib.mkEnableOption "Proton Mail Bridge";

  config = lib.mkIf config.myApps.proton-bridge.enable {
    services.protonmail-bridge.enable = true;
  };
}
