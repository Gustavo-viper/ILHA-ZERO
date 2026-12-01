#!/usr/bin/env bash
# Instala (ou atualiza) na VPS o servidor da lista de presença e as regras do Nginx.
# Uso, como root:  bash /var/www/lista-rosalia/servidor/instalar.sh
set -euo pipefail

D="${DOMINIO:-forgestudiostecnologias.com.br}"
APP=/var/www/lista-rosalia
CONF=/etc/nginx/sites-enabled/forge
SNIP=/etc/nginx/snippets/lista-rosalia.conf
UNIT=/etc/systemd/system/rosalia-api.service

[ "$(id -u)" = 0 ] || { echo "Rode como root"; exit 1; }
command -v python3 >/dev/null || { apt-get update -qq && apt-get install -y -qq python3; }

# 1) Serviço da API (roda com usuário isolado, só escuta em 127.0.0.1)
cat > "$UNIT" <<UNITEOF
[Unit]
Description=API da lista de presença da festa da Dona Rosália
After=network.target

[Service]
ExecStart=/usr/bin/python3 $APP/servidor/rosalia_api.py
Environment=ROSALIA_PORTA=8787
DynamicUser=yes
StateDirectory=rosalia
StateDirectoryMode=0700
Restart=always
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
MemoryMax=100M

[Install]
WantedBy=multi-user.target
UNITEOF
systemctl daemon-reload
systemctl enable -q rosalia-api
systemctl restart rosalia-api

# 2) Regras do Nginx: app + API + HTTPS + cabeçalhos de segurança
cp "$CONF" /root/forge.nginx.bak3
[ -f "$SNIP" ] && cp "$SNIP" /root/lista-rosalia.conf.bak3 || true
mkdir -p /etc/nginx/snippets
cat > "$SNIP" <<'NGINXEOF'
location = /rosalia { return 301 https://$host/rosalia/; }
location ^~ /rosalia/api/ {
    if ($scheme = http) { return 301 https://$host$request_uri; }
    proxy_pass http://127.0.0.1:8787/api/;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header Host $host;
    client_max_body_size 64k;
    add_header Cache-Control "no-store" always;
    add_header X-Content-Type-Options "nosniff" always;
}
location ^~ /rosalia/ {
    if ($scheme = http) { return 301 https://$host$request_uri; }
    alias /var/www/lista-rosalia/lista-compras-rosalia/;
    index index.html;
    add_header Strict-Transport-Security "max-age=31536000" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header X-Frame-Options "DENY" always;
    add_header Referrer-Policy "no-referrer" always;
    add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
    add_header Content-Security-Policy "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'" always;
}
NGINXEOF
grep -q lista-rosalia "$CONF" || sed -i --follow-symlinks "/server_name[^;]*${D//./\\.}/a\    include snippets/lista-rosalia.conf;" "$CONF"

volta() {
  cp /root/forge.nginx.bak3 "$CONF"
  [ -f /root/lista-rosalia.conf.bak3 ] && cp /root/lista-rosalia.conf.bak3 "$SNIP" || rm -f "$SNIP"
  nginx -t && systemctl reload nginx
  echo "!! ERRO: configuração do Nginx restaurada. Cole esta saída para o Claude."
  exit 1
}
nginx -t || volta
systemctl reload nginx
sleep 1

# 3) Conferência
API_LOCAL=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8787/api/convidados || true)
APP_HTTPS=$(curl -s -o /dev/null -w '%{http_code}' https://$D/rosalia/ || true)
CONV_HTTPS=$(curl -s -o /dev/null -w '%{http_code}' https://$D/rosalia/convite.html || true)
API_HTTPS=$(curl -s -o /dev/null -w '%{http_code}' https://$D/rosalia/api/convidados || true)
echo ">> API local: $API_LOCAL (esperado 401) | app: $APP_HTTPS | convite: $CONV_HTTPS | API pelo site: $API_HTTPS (esperado 401)"
[ "$APP_HTTPS" = 200 ] && [ "$API_HTTPS" = 401 ] || volta

echo
echo "================ TUDO CERTO ================"
echo " App da organização: https://$D/rosalia/"
echo " Convite:            https://$D/rosalia/convite.html"
echo " Senha da organização (guarde, é pedida na aba Convidados):"
echo "     $(cat /var/lib/rosalia/chave)"
echo "============================================"
