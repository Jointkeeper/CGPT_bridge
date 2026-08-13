# CGPT Bridge

CGPT Bridge — локальный безопасный мост между Custom GPT Actions и выбранными вами папками проектов. Он не получает доступ ко всему компьютеру: каждый корень проекта добавляется вручную.

Статус: pre-release v0.1. Уже доступны безопасное чтение, запись с локальным разрешением, Git status и именованные команды проверки. Обработка ассетов, Godot и управление UI будут подключаемыми адаптерами в следующих версиях.

```powershell
python -m pip install .
cgpt-bridge init
cgpt-bridge add-project my-project C:\Projects\my-project
cgpt-bridge schema > OPENAPI_READY.json
cgpt-bridge start
```

Не публикуйте локальный токен, `config.json`, логи, скриншоты и папку состояния. Не включайте запись, пока не готовы разрешить GPT изменять зарегистрированный проект.

Полная английская инструкция: [README.md](README.md).
