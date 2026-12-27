# ../../modules/hardware/audio.nix
{ config, lib, pkgs, ... }:

{
  # ALSA UCM "fixed boot" sequences: controls and LED bindings a card's UCM
  # profile creates once at boot. Other distros run them from alsa-utils'
  # udev rule (alsactl restore); NixOS never does - its persistence rule is
  # off under PipeWire, and passes -U (no UCM) anyway. On AMD laptops with an
  # ACP digital mic (ThinkPad X13 Gen 3) this is what creates
  # 'Mic ACP LED Capture Switch' and moves the mic-mute LED onto it; without
  # it the LED follows the unused headset-jack 'Capture Switch' (lit forever)
  # and muting the mic is software-only.
  options.myHardware.audio.ucmFixedBoot.enable =
    lib.mkEnableOption "ALSA UCM fixed boot sequences at boot (mic-mute LED on AMD ACP DMIC laptops)";

  config = lib.mkMerge [
    {
      # Disable legacy PulseAudio
      services.pulseaudio.enable = false;

      # Enable PipeWire (modern audio stack)
      services.pipewire = {
        enable = true;

        alsa = {
          enable = true;
          support32Bit = true; # needed for Steam/Wine
        };

        pulse.enable = true; # PulseAudio compatibility layer

        wireplumber.enable = true;
      };

      # PipeWire's default quantum (floating 32-2048, 1024 default) is right
      # for general desktop use; a fixed low quantum only helps live audio
      # production and otherwise costs power and risks xruns.

      # Real-time scheduling
      security.rtkit.enable = true;
    }

    (lib.mkIf config.myHardware.audio.ucmFixedBoot.enable {
      systemd.services.alsa-ucm-fixed-boot = {
        description = "Run ALSA UCM fixed boot sequences";
        wantedBy = [ "multi-user.target" ];
        after = [ "sound.target" ];
        # Must run once, before WirePlumber opens the cards: cset-new deletes and
        # recreates the control, so a re-run under a live session would yank it.
        before = [ "systemd-user-sessions.service" "display-manager.service" ];
        restartIfChanged = false;
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
        };
        path = [ pkgs.alsa-utils pkgs.systemd ];
        script = ''
          # The HDA profile looks up the ACP card, which registers after it.
          udevadm settle --timeout=15 || true
          for c in /proc/asound/card[0-9]*; do
            n=''${c##*card}
            # ENOENT = card has no fixed boot sequence; not an error
            if alsaucm -c "hw:$n" set _fboot "" 2>/dev/null; then
              echo "card $n: fixed boot sequence done"
            fi
          done
        '';
      };
    })
  ];
}
