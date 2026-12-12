# Перенос zvonki-check на srv 192.168.1.74

Бот работает на хосте в venv, потому что faster-whisper и PyAV тяжело собирать в Docker,
а на srv уже есть Python 3.13 и 16 CPU. Telegram идёт через SOCKS5-туннель
`kupl-tg-socks` (127.0.0.1:10808), LLM — на `127.0.0.1:8081`.

## Состав

- `/opt/zvonki` — git-клон `AndyShores/zvonki-check`, venv, `.env`, данные.
- `/opt/zvonki/data` — `zvonki.db`, `nnk.idx`, CSV НДТ (вне git).
- `/opt/zvonki/.cache/whisper` — HF-кэш `Systran/faster-whisper-small` (вне git).
- `/opt/zvonki/logs/bot.log` — журнал.
- `/etc/systemd/system/zvonki.service` — юнит из `deploy/zvonki.service`.

## Установка

```bash
python3 -m venv /opt/zvonki/venv
/opt/zvonki/venv/bin/pip install -r /opt/zvonki/requirements.txt
cp deploy/zvonki.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now zvonki
```

`.env` переносится с Windows-хоста вручную, права `600`. Проверка без polling:

```bash
cd /opt/zvonki && TEST=1 ./venv/bin/python bot.py
```

Перед запуском на srv остановить Windows-экземпляр, иначе два поллера конфликтуют.