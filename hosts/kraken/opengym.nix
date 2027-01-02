# ../../hosts/kraken/opengym.nix
#
# openGym (github.com/DuarteSantos8/openGym, 2027-01-02): workout + body-weight
# tracker, a PWA with a small Node API. Native, through upstream's flake.
#
#   https://gym.jpc.onl - LAN + tailnet only (AdGuard rewrite -> lanIp, like
#   cloud.jpc.onl); no tunnel route. Passkeys are bound to this exact name:
#   changing it invalidates every one of them.
#   data: /var/lib/opengym (rpool/safe/var, snapshotted)
#
# The first profile created becomes the admin. Before ever adding a tunnel
# route, set inviteOnly = true: until then anyone who reaches it can sign up.
# Update: move the tag in flake.nix, then `nix flake update opengym`.
{ config, inputs, pkgs, ... }:

let
  cfg = config.services.opengym;
  upstream = inputs.opengym.packages.${pkgs.stdenv.hostPlatform.system};
  host = "gym.jpc.onl";
  apiPort = 3030;         # upstream's default 3000 is AdGuard here

  proxy = extra: {
    proxyPass = "http://127.0.0.1:${toString apiPort}";
    recommendedProxySettings = false;
    # Overwritten, never appended: the API believes these headers
    # (CF-Connecting-IP first), so a client must not be able to set them.
    extraConfig = ''
      proxy_http_version 1.1;
      proxy_set_header Host $host;
      proxy_set_header X-Real-IP $remote_addr;
      proxy_set_header X-Forwarded-For $remote_addr;
      proxy_set_header X-Forwarded-Proto $scheme;
      proxy_set_header X-Forwarded-Host $host;
      proxy_set_header X-Forwarded-Server $hostname;
      proxy_set_header CF-Connecting-IP "";
      proxy_read_timeout 300s;
      proxy_send_timeout 300s;
      ${extra}
    '';
  };
in
{
  imports = [ inputs.opengym.nixosModules.default ];

  services.opengym = {
    enable = true;
    inherit apiPort;
    # Upstream's api.nix (v1.4.7, main too on 2027-01-02) copies only coach/
    # and the top-level modules, but server.js also imports integrations/,
    # library/, oidc/, ... -> ERR_MODULE_NOT_FOUND at start. Copy every folder;
    # drop this once their api.nix does.
    package = upstream // {
      opengym-api = upstream.opengym-api.overrideAttrs (old: {
        postInstall = (old.postInstall or "") + ''
          for d in */; do
            case "$d" in node_modules/|coach/|test/|scripts/) continue ;; esac
            cp -r "$d" $out/lib/opengym-api/
          done
        '';
      });
    };
    rpId = host;
    origin = "https://${host}";
    environment = {
      FIRST_USER_ADMIN = "1";
      TRUST_PROXY = "1";        # sign-in throttle per client, not per nginx
    };
  };

  # Own vhost instead of the module's nginx.enable, which changes nginx
  # settings for every site and lacks upstream's upload limits (their
  # web/nginx.conf.template is the reference for these locations).
  services.nginx.virtualHosts.${host} = {
    forceSSL = true;
    useACMEHost = host;
    root = cfg.web.root;
    locations = {
      # no-cache = revalidate (ETag), so an update shows up at once
      "/" = {
        tryFiles = "$uri $uri/ @root";
        extraConfig = ''add_header Cache-Control "no-cache";'';
      };
      # screens live behind the hash (/#/plan); any other path -> the app
      "@root".return = "302 /";
      # the whole workout history travels in one PUT
      "^~ /api/" = proxy "client_max_body_size 5m;";
      # photos/videos of custom exercises, streamed through
      "^~ /api/media/" = proxy ''
        client_max_body_size 112m;
        proxy_request_buffering off;
        proxy_buffering off;
      '';
      "^~ /exercise-media/".extraConfig = ''
        add_header Cache-Control "public, max-age=2592000";
        add_header Cross-Origin-Resource-Policy "same-origin" always;
      '';
    };
  };
  security.acme.certs.${host}.group = "nginx";

  networking.firewall.interfaces.enp4s0.allowedTCPPorts = [ 443 ];   # tailscale0 is trusted already

  myServices.alerts.failureUnits = [ "opengym-api" ];
}
