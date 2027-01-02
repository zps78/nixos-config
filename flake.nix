# flake.nix
{
  description = "multi-host NixOS config with Home Manager";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

    firefox-addons = {
      url = "gitlab:rycee/nur-expressions?dir=pkgs/firefox-addons";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    home-manager = {
      url = "github:nix-community/home-manager";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    noctalia = {
      url = "github:noctalia-dev/noctalia";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    noctalia-greeter = {
      url = "github:noctalia-dev/noctalia-greeter";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    plex-tui = {
      url = "github:so1omon563/plex-tui";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    zen-browser = {
      url = "github:0xc000022070/zen-browser-flake";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.home-manager.follows = "home-manager";
    };

    agenix = {
      url = "github:ryantm/agenix";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    # Network namespaces with a WireGuard tunnel for systemd services
    # (modules/services/vpn-torrent.nix - qBittorrent behind AirVPN).
    vpn-confinement.url = "github:Maroka-chan/VPN-Confinement";

    # openGym (workout tracker, hosts/kraken/opengym.nix): upstream's own flake
    # and NixOS module. Pinned to a release tag; main is the development branch.
    opengym = {
      url = "github:DuarteSantos8/openGym/v1.4.7?dir=contrib/nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    winapps = {
      url = "github:winapps-org/winapps";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    claude-desktop = {
      url = "github:nmcbride/claude-desktop-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    waydroid-script = {
      url = "github:casualsnek/waydroid_script";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    # Plain source (no flake.nix upstream), linked into FreeCAD's Mod
    # directory in modules/apps-user/freecad.nix instead of going through
    # FreeCAD's own (imperative, git-clone-based) Addon Manager. Only
    # addon/FreeCADMCP is used from this source; the freecad-mcp CLI (the MCP
    # server launched by Claude, not the in-FreeCAD addon) is built
    # separately as a Python application in the same module.
    freecad-mcp = {
      url = "github:neka-nat/freecad-mcp";
      flake = false;
    };

    # Separate FreeCAD AI addon - natural-language -> parametric feature tree,
    # not MCP/tool-calling. Zero third-party Python deps (stdlib urllib/json
    # only), so no packaging needed; just the repo itself linked into Mod/.
    # Supports pay-per-token cloud providers (Gemini/OpenAI/Anthropic/Grok/
    # OpenRouter), but also a no-key "Ollama / LM Studio" provider that talks
    # straight to a local OpenAI-compatible server - see
    # modules/apps-user/freecad.nix for which one this config points at.
    gpt4freecad = {
      url = "github:revhappy/GPT4FreeCAD";
      flake = false;
    };

    # FluidVoice's Linux AppImage (closed beta, local dictation) - the site's
    # download link always redirects to the newest release on
    # github.com/altic-dev/FluidVoice-Desktop, so `nix flake update` (or
    # `nix flake update fluidvoice-appimage`) picks up new versions and
    # flake.lock pins the exact file. Used by modules/apps-system/fluidvoice.nix.
    # If a new release is out but this lock is older, a machine without the
    # file in its store can't fetch the locked one any more: update the input.
    fluidvoice-appimage = {
      url = "file+https://fluidvoice.com/fluid/download/linux";
      flake = false;
    };

    # Matt Pocock's Claude Code skill pack (MIT). The repo is itself a plugin:
    # .claude-plugin/plugin.json lists the pack's skills (v1.3.2: the 27
    # engineering + productivity ones). Tracks main - releases are tags cut
    # from it, with no assets and no "latest release" URL to follow - so
    # `nix flake update mattpocock-skills` brings the current pack. Used by
    # modules/apps-user/claude-code.nix.
    mattpocock-skills = {
      url = "github:mattpocock/skills";
      flake = false;
    };
  };

  outputs = inputs@{ nixpkgs, home-manager, noctalia, noctalia-greeter, agenix, ... }:
    let
      system = "x86_64-linux";

      # makeUser "zp" ./home/users/zp.nix                     - one file
      # makeUser "zp" [ ./home/profiles/server.nix ]          - or a list
      # The username/home directory are set here, so a profile can be
      # shared by any account (user files may still set them; same value).
      makeUser = userName: userFiles: {
        home-manager.users.${userName} = {
          imports = [ noctalia.homeModules.default ]
            ++ map import (nixpkgs.lib.toList userFiles);
          home.username      = userName;
          home.homeDirectory = "/home/${userName}";
        };
      };

      mkHost = {
        hostname,
        users,
      }:
        nixpkgs.lib.nixosSystem {
          specialArgs = { inherit inputs; };

          modules =
            [
              ./hosts/${hostname}/configuration.nix
              home-manager.nixosModules.home-manager
              noctalia-greeter.nixosModules.default
              agenix.nixosModules.default
              {
                nixpkgs.hostPlatform = system;
                nixpkgs.config.allowUnfree = true;

                nixpkgs.overlays = [
                  # OnlyOffice's converter (x2t) builds against nodejs-slim's V8.
                  # nixpkgs moved nodejs-slim 24 -> 26 (2026-12-26), and Node 26's
                  # V8 no longer has v8::Context::GetIsolate(), which
                  # doctrenderer's js_internal/v8/inspector still calls -> the
                  # Document Server fails to build. Keep x2t on Node 24 while
                  # OnlyOffice is 10.0.0; a version bump turns this off - check
                  # it builds on 26, then delete this.
                  (final: prev: {
                    onlyoffice-documentserver =
                      if prev.onlyoffice-documentserver.version == "10.0.0"
                      then prev.onlyoffice-documentserver.override {
                        callPackage = fn: args:
                          final.callPackage fn (args // { nodejs-slim = final.nodejs-slim_24; });
                        # its servers (DocService, FileConverter) RUN on that node too: on 26 the
                        # DocService dies at start - buffer-equal-constant-time (via jws/jwa)
                        # reads SlowBuffer.prototype, gone since Node 25 (2026-12-28). Only
                        # package.nix's own npm builds; x2t keeps its callPackage above.
                        buildNpmPackage = final.buildNpmPackage.override { nodejs = final.nodejs_24; };
                      }
                      else prev.onlyoffice-documentserver;
                  })
                ];

                home-manager.useGlobalPkgs = true;
                home-manager.useUserPackages = true;
                home-manager.backupFileExtension = "backup";
                home-manager.extraSpecialArgs = { inherit inputs; };
              }
            ]
            ++ users;
        };

    in {
      nixosConfigurations = {

        # Fleet installer ISO (installer/iso.nix) - same nixpkgs as the hosts.
        #   nix build .#nixosConfigurations.installer.config.system.build.isoImage
        installer = nixpkgs.lib.nixosSystem {
          specialArgs = { inherit inputs; };
          modules = [
            "${nixpkgs}/nixos/modules/installer/cd-dvd/installation-cd-minimal.nix"
            ./installer/iso.nix
            {
              nixpkgs.hostPlatform = system;
              nixpkgs.config.allowUnfree = true;
            }
          ];
        };

        # NAS + game-streaming server (Jonsbo N5, krieger's old internals).
        # Headless; see hosts/kraken/configuration.nix and INSTALL.md.
        kraken = mkHost {
          hostname = "kraken";
          users = [
            (makeUser "zp" [ ./home/profiles/server.nix ])   # admin: SSH, wheel, docker - lean
            (makeUser "steam" ./home/users/steam.nix)    # unprivileged Sunshine/Steam session
          ];
        };

        kepler = mkHost {
          hostname = "kepler";
          users = [
            (makeUser "sc" ./home/users/sc.nix)
          ];
        };

        kimi = mkHost {
          hostname = "kimi";
          users = [
            (makeUser "zp" [ ./home/profiles/server.nix ])   # admin: SSH, wheel - lean, no desktop apps
            (makeUser "gt" ./home/users/gt.nix)              # autologin/Sunshine session
          ];
        };


        krugerrand = mkHost {
          hostname = "krugerrand";
          users = [
            (makeUser "zp" ./home/users/zp.nix)
            (makeUser "sc" ./home/users/sc.nix)               # Miguel - krugerrand becomes his (2026-12-15); zp goes at handover
          ];
        };

        kuro = mkHost {
          hostname = "kuro";
          users = [
            (makeUser "zp" ./home/users/zp.nix)
          ];
        };
      };
    };
}
