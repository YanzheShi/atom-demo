#!/usr/bin/env bash
# 一键把 atom-demo 装成 systemd 服务 + nginx 反代（80）
set -e
APP=/home/ubuntu/atom-demo

sudo tee /etc/systemd/system/atom-demo.service >/dev/null <<'UNIT'
[Unit]
Description=Atoms Demo (skill-engine web builder)
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/atom-demo
Environment=ATOMS_SINGLE_PORT=1
Environment=ATOMS_BIND_HOST=127.0.0.1
Environment=ATOMS_MAIN_PORT=8000
Environment=PYTHONUNBUFFERED=1
ExecStart=/home/ubuntu/atom-demo/.venv/bin/python run.py
Restart=always
RestartSec=3
StandardOutput=append:/home/ubuntu/atom-demo/app.log
StandardError=append:/home/ubuntu/atom-demo/app.log

[Install]
WantedBy=multi-user.target
UNIT

pkill -f "$APP/.venv/bin/python run.py" 2>/dev/null || true
sleep 1
sudo systemctl daemon-reload
sudo systemctl enable atom-demo >/dev/null 2>&1
sudo systemctl restart atom-demo

sudo tee /etc/nginx/sites-available/atom-demo >/dev/null <<'CONF'
server {
    listen 80 default_server;
    server_name _;

    client_max_body_size 8m;
    proxy_read_timeout 3600s;
    proxy_send_timeout 3600s;

    # 访问口令（当前是关掉的，方便评审直接打开；要开就取消注释再 reload）
    # sudo htpasswd -cb /etc/nginx/.htpasswd demo 你的密码
    # auth_basic "Atoms Demo";
    # auth_basic_user_file /etc/nginx/.htpasswd;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Connection "";

        # SSE：必须关掉缓冲，否则过程事件会被攒着一次性吐出
        proxy_buffering off;
        proxy_cache off;
        chunked_transfer_encoding on;
    }
}
CONF

sudo ln -sf /etc/nginx/sites-available/atom-demo /etc/nginx/sites-enabled/atom-demo
sudo rm -f /etc/nginx/sites-enabled/default
# 访问口令现在默认关闭（见上面注释）。要开的话先设密码，再取消 conf 里的注释：
# sudo htpasswd -cb /etc/nginx/.htpasswd demo "$DEMO_PASSWORD"
sudo nginx -t
sudo systemctl reload nginx

# 放行 80（Oracle 镜像默认在最后一条 REJECT 兜底，必须插到它前面）
sudo iptables -C INPUT -p tcp --dport 80 -j ACCEPT 2>/dev/null \
  || sudo iptables -I INPUT 5 -p tcp --dport 80 -j ACCEPT
sudo sh -c 'iptables-save > /etc/iptables/rules.v4' 2>/dev/null || true

sleep 3
echo "== 自检 =="
curl -s -o /dev/null -w "healthz(本机直连8000)=%{http_code}\n" http://127.0.0.1:8000/healthz
curl -s -o /dev/null -w "通过 nginx=%{http_code}\n" http://127.0.0.1/
sudo systemctl is-active atom-demo
