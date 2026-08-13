# CGPT Bridge

CGPT Bridge — локальный безопасный мост между Custom GPT Actions и выбранными вами папками проектов. Он не получает доступ ко всему компьютеру: каждый корень проекта добавляется вручную.

Версия 1.0 содержит шесть рабочих Actions: файлы проекта, binary assets (PNG с проверкой структуры и обычные бинарные файлы), validation, Git и администрирование моста. Godot и управление UI намеренно не входят в этот релиз.

```powershell
pipx install cgpt-bridge
cgpt-bridge init
cgpt-bridge add-project my-project C:\Projects\my-project
cgpt-bridge doctor
cgpt-bridge schema --server-url https://your-authenticated-tunnel.example > OPENAPI_READY.json
cgpt-bridge start
```

Запись включается отдельно через `cgpt-bridge writes on`. При замене файла GPT обязан передавать его актуальный SHA-256; удаление переносит файл в корзину моста. Не публикуйте локальный токен, `config.json`, логи, скриншоты и папку состояния.

Полная английская инструкция: [README.md](README.md).
