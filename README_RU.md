# CGPT Bridge

CGPT Bridge — локальный, самостоятельно хостящийся защитный барьер между Custom GPT Action и выбранными вами папками проектов. Он не получает доступ ко всему компьютеру: каждый корень проекта добавляется вручную.

Мост отдаёт ровно шесть Actions (у Custom GPT жёсткий лимит на число зарегистрированных Actions), и каждый из них внутри диспетчеризует десятки именованных значений `operation`: доступ к файлам, бинарные assets, выполнение кода/валидация, рефакторинг, транзакции, Git и администрирование моста. Кроссплатформенность (Windows/macOS/Linux) — жёсткое требование проекта, поэтому в нём нет и не будет никакой автоматизации Godot или desktop UI — см. [Вне рамок проекта](#вне-рамок-проекта).

## Модель безопасности

- Сервер по умолчанию слушает только `127.0.0.1`.
- Каждый корень проекта регистрируется вами явно.
- Команды никогда не идут через shell (`subprocess` вызывается с `shell=False`); произвольный исполняемый файл может быть запущен только если вы заранее добавили его в `command_allowlist` этого проекта в `config.json`.
- Правки файлов, запись assets, транзакции, мутирующие операции Git (branch/merge/stash/worktree), `python_run`, `run_command`, `repeat_validation` и операции сравнения поведения (behavior-diff) требуют включённого локального тумблера записи (`cgpt-bridge writes on`). Операции только для чтения — status/diff/log, именованные валидации, `python_compile`, `discover_commands`, `dependency_inspect` и «find»-операции рефакторинга — работают без него.
- Каждая операция Git, мутирующая ветку или HEAD, принимает необязательный `expected_branch` для optimistic-concurrency: вызов завершится ошибкой, если репозиторий успел переключиться на другую ветку с момента вашей последней проверки.
- Обход директорий (path traversal) и типичные пути с секретами отклоняются.
- Сгенерированный токен Action хранится в локальной директории состояния и никогда не попадает в схему.

## Установка

Требуется Python 3.11+ и Git для операций с Git.

```bash
pipx install cgpt-bridge
cgpt-bridge init
cgpt-bridge add-project my-project /absolute/path/to/project --asset-dir assets --staging-dir /absolute/path/to/staging
cgpt-bridge schema --server-url https://your-authenticated-tunnel.example > OPENAPI_READY.json
cgpt-bridge start
```

Если вы работаете из исходников — используйте `python -m pip install .`. На Windows указывайте абсолютный путь вида `C:\Projects\my-project`. Пока пакет не опубликован на PyPI, ставьте публичный GitHub-релиз командой `pipx install git+https://github.com/<owner>/CGPT_bridge.git@v1.0.0`.

`cgpt-bridge doctor` проверяет наличие Git, зарегистрированные корни проектов и настроенные исполняемые файлы валидации. Состояние хранится вне репозитория: `%LOCALAPPDATA%\CGPT Bridge` на Windows, `~/Library/Application Support/CGPT Bridge` на macOS и `$XDG_STATE_HOME/CGPT Bridge` (или `~/.local/state/CGPT Bridge`) на Linux.

Чтобы использовать отдельную директорию состояния при тестировании, ставьте `--state-dir` перед командой, например: `cgpt-bridge --state-dir C:\Temp\cgpt-bridge init`. Именованные задачи валидации задаются как литеральные массивы аргументов команды в локальном `config.json`; формат показан в [examples/config.example.json](examples/config.example.json).

### Поля конфигурации на уровне проекта

`cgpt-bridge add-project` выставляет флагами только `--asset-dir` и `--staging-dir`. Есть ещё три настройки на уровне проекта, но задаются они прямым редактированием `config.json` — отдельного CLI-флага для них пока нет:

```json
{
  "projects": {
    "my-project": {
      "python_executable": "/absolute/path/to/venv/bin/python",
      "command_allowlist": ["pytest", "ruff", "npm"],
      "protected_branches": ["main", "master"]
    }
  }
}
```

- `python_executable` — интерпретатор, который используют `python_run`/`python_compile`/`python_behavior_diff` и Python-ветка `dependency_inspect`; если оставить пустым, используется интерпретатор, которым запущен сам мост.
- `command_allowlist` — исполняемые файлы, которые разрешено запускать `run_command` (и `command_behavior_diff`); по умолчанию пуст, поэтому `run_command` будет отклонён, пока вы не добавите туда записи.
- `protected_branches` — ветки, которые `delete_branch` и `delete_merged_branches` отказываются удалять; по умолчанию `["main", "master"]`.

## Настройка Custom GPT

1. Запустите мост.
2. Опубликуйте его loopback-эндпоинт через доверенный туннель, сохранив аутентификацию.
3. Выполните `cgpt-bridge schema --server-url https://your-tunnel.example` и добавьте полученный JSON в **Actions** Custom GPT.
4. Настройте аутентификацию как bearer-токен, взяв значение из локального конфигурационного файла.

Custom GPT Actions не может прикрепить локальный скриншот в текущий чат. Никогда не публикуйте мост без аутентификации и не регистрируйте корни проектов, к которым GPT не должен иметь доступ.

## Actions

Каждый Action соответствует одному маршруту и принимает поле `operation`, которое выбирает конкретное поведение; авторитетный список операций — в [`src/cgpt_bridge/schema.py`](src/cgpt_bridge/schema.py) (словарь `_ACTIONS`). `bridgeEdit`, `bridgeAsset`, `bridgeGit` и `bridgeValidate` помечены в сгенерированной схеме как `x-openai-isConsequential`, поскольку каждый из них может выполнять код, менять файлы или мутировать состояние Git.

| Action | Маршрут | Операции |
| --- | --- | --- |
| `bridgeRead` | `/bridge/read` | `projects`, `tree`, `read`, `search`, `metadata`, `read_many`, `batch_metadata`, `find_duplicate_blocks`, `find_python_references`, `find_related_tests` |
| `bridgeEdit` | `/bridge/edit` | `create`, `write`, `replace`, `patch`, `delete`, `apply_patch`, `trash_tree`, `split_file`, `project_replace`, `transaction`, `preview_transaction` |
| `bridgeAsset` | `/bridge/asset` | `create_binary`, `write_binary`, `import`, `metadata`, `image_inspect`, `validate`, `delete` |
| `bridgeValidate` | `/bridge/validate` | `run`, `python_run`, `python_compile`, `discover_commands`, `run_command`, `dependency_inspect`, `repeat_validation`, `command_behavior_diff`, `python_behavior_diff` |
| `bridgeGit` | `/bridge/git` | `status`, `diff`, `branches`, `log`, `worktrees`, `stage`, `commit`, `unstage`, `create_branch`, `switch_branch`, `delete_branch`, `delete_merged_branches`, `merge_branch`, `abort_merge`, `fast_forward_branch`, `list_conflicts`, `checkout_ours`, `checkout_theirs`, `resolve_delete_modify`, `stash_list`, `stash_push`, `stash_show`, `stash_drop`, `stash_apply`, `stash_pop`, `stash_branch`, `cherry_pick`, `cherry_pick_abort`, `cherry_pick_continue`, `identity`, `set_identity`, `restore_path`, `read_at_ref`, `show_commit`, `changed_files`, `diff_refs`, `merge_base`, `is_ancestor`, `ahead_behind`, `worktree_add`, `worktree_remove`, `worktree_prune` |
| `bridgeAdmin` | `/bridge/admin` | `status`, `audit`, `backups`, `consent` |

`bridgeAsset import` принимает только basename файла, лежащего в настроенной вами staging-директории. Создание/запись бинарных файлов принимает PNG (со структурной проверкой) или произвольные бинарные данные, ограничено 8 МиБ и требует SHA-256 при замене существующего файла. Любое удаление (и `trash_tree`) перемещает содержимое в корзину, принадлежащую мосту, вместо удаления. Именованная валидация запускает только литеральные массивы команд из вашей локальной конфигурации.

### Файлы и поиск — новое в `bridgeRead` / `bridgeEdit`

- `read_many` / `batch_metadata` — пакетное чтение или получение метаданных сразу по нескольким путям за один вызов, с ошибкой по конкретному элементу вместо провала всего пакета.
- У `search` появился `mode` (`content`, `files` или `count`), пагинация через курсор и несколько сниппетов-совпадений на файл (`max_matches_per_file`).
- `apply_patch` применяет unified diff к одному файлу (SHA-256 обязателен, как для `write`/`patch`).
- `trash_tree` переносит в корзину моста целую неотслеживаемую директорию; отказывается работать с директориями, содержащими файлы под Git, если не передать `require_untracked=false`.

### Выполнение и валидация (`bridgeValidate`)

Реализовано в [`src/cgpt_bridge/execution.py`](src/cgpt_bridge/execution.py):

- `run` — запуск одной из именованных команд из `validation` в конфиге проекта (без изменений по сравнению с прежними версиями).
- `python_run` / `python_compile` — выполнение или `py_compile`-проверка Python-файла с разобранными traceback'ами/диагностикой плюс сырые stdout/stderr, а не просто код возврата.
- `discover_commands` — поиск запускаемых команд проекта в Makefile, скриптах `pyproject.toml` и директории `scripts/`.
- `run_command` — запуск одного разрешённого (allowlisted) исполняемого файла с аргументами; исполняемый файл должен уже быть в `command_allowlist` проекта, иначе вызов отклоняется.
- `dependency_inspect` — инспекция зависимостей Python (`pip`) или Node (`npm`): `tree`, `outdated` или `why` — почему подтянут конкретный пакет.
- `repeat_validation` — повторный запуск Python-цели N раз для выявления нестабильного/недетерминированного поведения.
- `command_behavior_diff` / `python_behavior_diff` — запуск одной и той же команды (или Python-цели) на двух Git-ref, каждый раз в изолированном временном worktree, со сравнением результатов.

### Рефакторинг (`bridgeRead` / `bridgeEdit`)

Реализовано в [`src/cgpt_bridge/refactor.py`](src/cgpt_bridge/refactor.py):

- `find_duplicate_blocks` — поиск повторяющихся блоков строк в текстовых файлах под заданным префиксом (настраиваемые `min_lines`, `min_chars`, `max_occurrences`).
- `split_file` — разбиение одного файла на несколько по границам символов (функций/классов).
- `project_replace` — поиск/замена по всему проекту (обычный текст или regex) с превью в режиме dry-run перед тем, как `apply=true` реально что-то запишет.
- `find_python_references` — поиск упоминаний Python-символа по проекту на основе AST.
- `find_related_tests` — эвристическое сопоставление символа/файла с исходным кодом и наиболее вероятно покрывающими его тестовыми файлами.

### Транзакции (`bridgeEdit`)

Реализовано в [`src/cgpt_bridge/transactions.py`](src/cgpt_bridge/transactions.py): `transaction` атомарно применяет пакет правок файлов (`write`, `patch_lines` или `apply_patch` на файл, до 50 операций за вызов) сразу к нескольким файлам — при любом сбое откатываются все записи, уже сделанные в рамках этого же вызова. `preview_transaction` прогоняет тот же пакет в режиме dry-run: возвращает diff и проверку синтаксиса Python по каждому файлу, ничего не записывая.

### Git (`bridgeGit`)

Реализовано в [`src/cgpt_bridge/git_ops.py`](src/cgpt_bridge/git_ops.py), в дополнение к исходным status/diff/log/stage/commit/worktrees:

- Ветки — `create_branch`, `switch_branch`, `delete_branch`, `delete_merged_branches`, `fast_forward_branch`.
- Слияние — `merge_branch` (режим `default`/`ff-only`/`no-ff`) при конфликте возвращает структурированный ответ (`conflict`, `conflicts`, `merge_in_progress`) вместо исключения; `abort_merge` отменяет незавершённое слияние.
- Cherry-pick — `cherry_pick`, `cherry_pick_abort`, `cherry_pick_continue`.
- Stash — `stash_push`, `stash_list`, `stash_show`, `stash_drop`, `stash_apply`, `stash_pop`, `stash_branch`.
- Worktree — `worktree_add`, `worktree_remove`, `worktree_prune`.
- Разрешение конфликтов — `list_conflicts`, `checkout_ours`, `checkout_theirs`, `resolve_delete_modify`.
- Инспекция ref — `merge_base`, `is_ancestor`, `ahead_behind`, `show_commit`, `changed_files`, `diff_refs`, `read_at_ref`, `restore_path`.
- Идентичность — `identity` (чтение) и `set_identity` (`user.name`/`user.email` на уровне проекта).

Удалённые операции (push/pull/fetch/clone) не предоставляются — любая операция Git остаётся локальной, в пределах зарегистрированного корня проекта.

## Вне рамок проекта

В CGPT Bridge намеренно нет интеграции с Godot, управления desktop UI, автоматизации мыши/клавиатуры, скриншотов, визуального ревью или обращений к внешним vision-моделям — этот класс возможностей завязан на Windows (Godot/визуальная автоматизация UI), а кроссплатформенность — жёсткое требование проекта. Также нет встроенного провайдера туннелей и удалённых операций Git (push/pull/fetch/clone). Выполнение кода как таковое есть (`python_run`, `run_command`, операции behavior-diff), но оно намеренно узкое: без интерпретации shell, и произвольные исполняемые файлы запускаются только если вы явно добавили их в `command_allowlist` проекта.

## Разработка

```bash
python -m unittest discover -s tests -v
python -m pip install .
python scripts/check_release_hygiene.py
```

Полная английская версия: [README.md](README.md); также см. [SECURITY.md](SECURITY.md) и [CONTRIBUTING.md](CONTRIBUTING.md).
