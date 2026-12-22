"""Сборка открытого репозитория из этого: разрешённые файлы → проверка → коммит [→ push].

Открытая копия руками не правится. Скрипт берёт отслеживаемые git файлы этого репозитория, кроме
перечисленных в `publish/exclude.txt`, раскладывает их в каталог открытой копии (удаляя там то,
чего больше нет), ищет в текстах и путях слова из `publish/forbidden.txt`, прогоняет в собранной
копии ruff, pyright и pytest (без переменных `KD2_*` — как на чистой машине) и коммитит от автора,
заданного в git открытой копии. Строки соавторов не добавляются. Отправка — только с `--push`.

Если каталога `publish/` нет (скрипт запущен в самой открытой копии), публиковать нечего.

Запуск: `uv run python scripts/publish.py -m "сообщение" [--target КАТАЛОГ] [--push] [--no-checks]`;
каталог по умолчанию — `KD2_PUBLISH_DIR` или вложенный `kd-rules-mcp-public`.

Вложение к релизу: `uv run python scripts/publish.py --attach-cfe vX.Y.Z [--cfe ФАЙЛ]
[--target КАТАЛОГ]` прикладывает собранное расширение (по умолчанию
`kdbase/build/kd2-rules-file-load.cfe`) к уже созданному релизу тега: сначала
`kdbase/extension_build.py verify` (сборка соответствует исходникам), затем `gh release upload …
--clobber` из открытой копии. Релиз тега создаёт GitHub Actions после push тега; `.cfe` в Actions
не собрать (нужны платформа 1С и база), поэтому этот шаг — локальный, после релиза.

Код выхода: 0 — опубликовано или открытая копия уже совпадает; 1 — запретные слова; 2 — проверки в
собранной копии не прошли; 3 — не выполнено условие запуска (нет `publish/`, копия не git, есть
незакоммиченные изменения, не передан `-m`); 4 — ошибка команды git; 5 — расширение не приложено
к релизу (сборка устарела, нет релиза, ошибка `gh`). Причина печатается в stderr.
"""

import argparse
import fnmatch
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from kd_rules_mcp.console import utf8_stdout

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "publish"
BINARY = {".epf", ".erf", ".cf", ".cfe", ".dt", ".1cd", ".bin", ".png", ".jpg", ".ico", ".zip"}

EXIT_OK = 0
EXIT_FORBIDDEN = 1
EXIT_CHECKS = 2
EXIT_SETUP = 3
EXIT_GIT = 4
EXIT_RELEASE = 5
CFE = ROOT / "kdbase" / "build" / "kd2-rules-file-load.cfe"


class PublishStop(Exception):
    """Остановка публикации: код выхода и причина для stderr."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def main() -> None:
    utf8_stdout()
    parser = argparse.ArgumentParser(description="Сборка и публикация открытого репозитория")
    parser.add_argument("-m", "--message", help="сообщение коммита открытой копии")
    parser.add_argument("--target", type=Path, help="каталог открытой копии (git-репозиторий)")
    parser.add_argument("--push", action="store_true", help="после коммита отправить в origin")
    parser.add_argument("--no-checks", action="store_true", help="не запускать ruff/pyright/pytest")
    parser.add_argument(
        "--attach-cfe",
        metavar="ТЕГ",
        help="приложить собранный .cfe к релизу тега (вместо публикации)",
    )
    parser.add_argument("--cfe", type=Path, default=CFE, help="файл расширения для --attach-cfe")
    args = parser.parse_args()
    raise SystemExit(publish(args))


def publish(args: argparse.Namespace) -> int:
    """Публикация целиком; возвращает код выхода, причину остановки печатает в stderr."""
    try:
        if getattr(args, "attach_cfe", None):
            _attach_cfe(args.attach_cfe, args.cfe, (args.target or _default_target()).resolve())
        else:
            _publish(args)
    except PublishStop as stop:
        print(stop, file=sys.stderr)
        return stop.code
    return EXIT_OK


def _publish(args: argparse.Namespace) -> None:
    if not args.message:
        raise PublishStop(EXIT_SETUP, "Нужно сообщение коммита: -m «…»")
    if not CONFIG.is_dir():
        raise PublishStop(
            EXIT_SETUP, "Нет каталога publish/: публикация делается из рабочего репозитория"
        )
    target = (args.target or _default_target()).resolve()
    if not (target / ".git").is_dir():
        raise PublishStop(
            EXIT_SETUP, f"{target} — не git-репозиторий: склонируйте открытый репозиторий туда"
        )
    if _git(ROOT, "status", "--porcelain").strip():
        raise PublishStop(
            EXIT_SETUP, "В рабочем репозитории есть незакоммиченные изменения — сначала коммит"
        )

    files = _published_files()
    _sync(files, target)
    hits = _forbidden_hits(target, files)
    if hits:
        print("Запретные слова:")
        for hit in hits[:50]:
            print(f"  {hit}")
        _git(target, "checkout", "--", ".")
        _git(target, "clean", "-fdq")
        raise PublishStop(EXIT_FORBIDDEN, f"Запретных слов: {len(hits)} — публикация остановлена")
    print(f"Собрано файлов: {len(files)}; запретных слов нет")

    if not args.no_checks:
        _checks(target)

    _git(target, "add", "-A")
    status = _git(target, "status", "--short")
    if not status.strip():
        print("Изменений нет — открытая копия уже совпадает")
        return
    print(status.rstrip())
    _git(target, "commit", "-q", "-m", args.message)
    print(_git(target, "log", "-1", "--format=%h %an <%ae> | %s").strip())
    if args.push:
        _git(target, "push", "-q")
        print("Отправлено в origin")
    else:
        print("Не отправлено: проверьте и запустите с --push (или git push в открытой копии)")


def _attach_cfe(tag: str, cfe: Path, target: Path) -> None:
    """Проверенная сборка расширения → вложение к релизу тега в открытом репозитории."""
    if not (target / ".git").is_dir():
        raise PublishStop(
            EXIT_SETUP, f"{target} — не git-репозиторий: склонируйте открытый репозиторий туда"
        )
    verify = subprocess.run(
        [sys.executable, str(ROOT / "kdbase" / "extension_build.py"), "verify", "--cfe", str(cfe)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if verify.returncode != 0:
        print(verify.stdout[-2000:])
        raise PublishStop(
            EXIT_RELEASE,
            f"{cfe.name} не прошёл verify: соберите заново (kdbase/extension_build.py build)",
        )
    upload = subprocess.run(
        ["gh", "release", "upload", tag, str(cfe), "--clobber"],
        cwd=target,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if upload.returncode != 0:
        raise PublishStop(
            EXIT_RELEASE,
            f"gh release upload {tag}: {upload.stderr.strip()} "
            "(релиз создаёт Actions после push тега)",
        )
    print(f"{cfe.name} приложен к релизу {tag}")


def _default_target() -> Path:
    configured = os.environ.get("KD2_PUBLISH_DIR")
    return Path(configured) if configured else ROOT / "kd-rules-mcp-public"


def _published_files() -> list[str]:
    """Отслеживаемые файлы, кроме исключённых."""
    patterns = _lines(CONFIG / "exclude.txt")
    tracked = _git(ROOT, "-c", "core.quotePath=false", "ls-files").splitlines()
    return [path for path in tracked if not any(_excluded(path, p) for p in patterns)]


def _excluded(path: str, pattern: str) -> bool:
    if pattern.endswith("/"):
        prefix = pattern.rstrip("/")
        parts = path.split("/")
        return any(
            fnmatch.fnmatchcase("/".join(parts[:depth]), prefix) for depth in range(1, len(parts))
        )
    return fnmatch.fnmatchcase(path, pattern)


def _sync(files: list[str], target: Path) -> None:
    """Раскладывает файлы в открытую копию и удаляет там отслеживаемые, которых больше нет."""
    wanted = set(files)
    for path in _git(target, "-c", "core.quotePath=false", "ls-files").splitlines():
        if path not in wanted:
            (target / path).unlink(missing_ok=True)
            _remove_empty_parents(target, (target / path).parent)
    for path in files:
        source, destination = ROOT / path, target / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.is_file() or destination.read_bytes() != source.read_bytes():
            shutil.copyfile(source, destination)


def _remove_empty_parents(target: Path, folder: Path) -> None:
    """Удаляет опустевшие каталоги до корня копии: пустая папка скилла сервера
    (`our_skills.is_our_skill`) — тоже копия для теста `test_skills.py`."""
    while folder != target and folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
        folder = folder.parent


def _forbidden_hits(target: Path, files: list[str]) -> list[str]:
    """Совпадения запретных слов: `файл:строка: слово` (и в путях файлов)."""
    words = [re.compile(line, re.IGNORECASE) for line in _lines(CONFIG / "forbidden.txt")]
    hits: list[str] = []
    for path in files:
        for word in words:
            if match := word.search(path):
                hits.append(f"{path}: путь содержит «{match.group(0)}»")
        if Path(path).suffix.lower() in BINARY:
            continue
        text = (target / path).read_bytes().decode("utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), 1):
            for word in words:
                if match := word.search(line):
                    hits.append(f"{path}:{number}: «{match.group(0)}»")
    return hits


def _checks(target: Path) -> None:
    """ruff, pyright и pytest в открытой копии — без переменных KD2_* и чужого окружения."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("KD2_") and k != "VIRTUAL_ENV"}
    commands = [
        ["uv", "sync", "-q"],
        ["uv", "run", "ruff", "format", "--check", "-q"],
        ["uv", "run", "ruff", "check", "-q"],
        ["uvx", "pyright"],
        ["uv", "run", "pytest", "-q", "-p", "no:cacheprovider"],
    ]
    for command in commands:
        result = subprocess.run(
            command,
            cwd=target,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        tail = (result.stdout + result.stderr).strip().splitlines()[-1:] or [""]
        print(f"{' '.join(command[:3])}: {'OK' if result.returncode == 0 else 'ОШИБКА'} {tail[0]}")
        if result.returncode != 0:
            print((result.stdout + result.stderr)[-3000:])
            raise PublishStop(EXIT_CHECKS, "Проверки в открытой копии не прошли — коммит не сделан")


def _lines(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8"
    )
    if result.returncode != 0:
        raise PublishStop(EXIT_GIT, f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


if __name__ == "__main__":
    main()
