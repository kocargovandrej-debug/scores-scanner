#!/usr/bin/env bash
# Установка сканера Scores24 (v7.0) на VPS Ubuntu 22.04
# Запуск от root:  bash install.sh
set -e
echo "=== Установка сканера Scores24 ==="

if [ "$(id -u)" != "0" ]; then
  echo "Запусти от root:  sudo bash install.sh"
  exit 1
fi

echo "[1/5] Обновление системы..."
apt-get update -y
apt-get install -y python3 wget

echo "[2/5] Скачивание бота..."
mkdir -p /root/scores-bot
wget -q -O /root/scores-bot/scores_trends_bot_v7_0.py \
  https://raw.githubusercontent.com/kocargovandrej-debug/scores-scanner/main/scores_trends_bot_v7_0.py
echo "      скачано: $(wc -c < /root/scores-bot/scores_trends_bot_v7_0.py) байт"

echo "[3/5] Токен Telegram (ввод скрытый — на экране не отразится):"
read -rsp "Вставь токен и нажми Enter: " TOKEN; echo
read -rsp "Вставь chat_id и нажми Enter: " CHAT; echo

cat > /root/scores-bot/config.json <<EOF
{
  "telegram_token": "$TOKEN",
  "telegram_chat_id": "$CHAT",
  "dry_run": false,
  "interval_seconds": 180,
  "min_odd": 1.6,
  "max_odd": 2.0,
  "max_age_minutes": 20,
  "series_min": 8,
  "sports": [],
  "max_messages_per_cycle": 3,
  "max_other_per_cycle": 1,
  "max_verify_per_cycle": 4
}
EOF
echo "      config.json записан"

echo "[4/5] Регистрация службы (автозапуск и перезапуск после сбоев)..."
cat > /etc/systemd/system/scores-bot.service <<EOF
[Unit]
Description=Scores24 live trends bot
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=/root/scores-bot
ExecStart=/usr/bin/python3 -u /root/scores-bot/scores_trends_bot_v7_0.py
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now scores-bot

echo "[5/5] Проверка статуса..."
sleep 8
systemctl --no-pager status scores-bot | head -n 6
echo
echo "=== Готово. Журнал в реальном времени: journalctl -u scores-bot -f ==="
