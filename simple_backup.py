# -*- coding: utf-8 -*-
"""
Простой Бэкап — программа резервного копирования для Windows.

Два независимых действия, у каждого своё расписание (дни недели и время):

  КОПИРОВАНИЕ
    Копирует отмеченные папки всех источников в <Бэкап в>\\full_ГГГГ-ММ-ДД\\<источник>\\<папка>
    (robocopy /MIR). Видео и исключённые папки пропускаются. Потом удаляет копии старше N дней
    (последнюю удачную и копию, которая ждёт архивации, не удаляет никогда).

  АРХИВАЦИЯ
    Берёт выбранную копию (последнюю удачную, копию за день недели или конкретную дату),
    упаковывает каждую папку в 7z во временный файл, проверяет архив (7z t) и только после
    проверки переименовывает его в <Архив на>\\<год>\\full_ДАТА\\<источник>\\<папка>.7z.
    Когда все архивы готовы, кладёт рядом файл _ГОТОВО.txt.
    Архивируются только копии, которые завершились без ошибок.

  Копирование и архивация никогда не идут одновременно: второй процесс ждёт, пока закончится первый.

Запуск:
  SimpleBackup-X.Y.Z.exe              — окно (спросит пароль)
  SimpleBackup-X.Y.Z.exe --tray       — сразу в трей, без окна и без пароля (автозапуск с Windows)
  SimpleBackup-X.Y.Z.exe --copy       — копирование без окна (Планировщик заданий)
  SimpleBackup-X.Y.Z.exe --archive    — архивация без окна (Планировщик заданий)
  SimpleBackup-X.Y.Z.exe --version    — показать версию
"""
import base64
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

__version__ = "1.1.0"  # при каждой новой сборке: 1.0.6, 1.0.7, ...

APP_NAME = "SimpleBackup"
TASK_COPY = "SimpleBackup-Copy"
TASK_ARCHIVE = "SimpleBackup-Archive"
TASK_RESUME = "SimpleBackup-Resume"  # при входе в Windows: докопировать прерванное или пропущенное
RESUME_DELAY = 120                   # секунд после входа: пусть подключатся Google Диск и сетевые диски
RESUME_SOURCE_WAIT = 15 * 60         # сколько ждать, пока источник станет доступен
RESUME_POLL = 60
OLD_TASK = "SimpleBackup"  # задача версии 1.0.0, удаляется при сохранении
PREFIX = "full_"  # название копии по умолчанию (к нему добавляется дата)
BAD_NAME_CHARS = '\\/:*?"<>|'
DONE_FILE = "_ГОТОВО.txt"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # не показывать окна консоли
LOCK_POLL = 10           # секунд между проверками, свободен ли другой процесс
LOCK_WAIT_MAX = 12 * 3600
DAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
DAYS_FULL = ["понедельник", "вторник", "среду", "четверг", "пятницу", "субботу", "воскресенье"]
DAYS_PS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def app_dir():
    return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), APP_NAME)


def config_file():
    return os.path.join(app_dir(), "config.json")


def state_file():
    return os.path.join(app_dir(), "state.json")


# Группы типов файлов, которые можно не копировать: (ключ, название, расширения по умолчанию).
# В настройках: skip_<ключ> (вкл/выкл) и <ключ>_ext (список, можно править).
EXCLUDE_GROUPS = [
    ("video", "Видео", "mp4 avi mkv mov wmv flv mpeg mpg webm m4v 3gp"),
    ("audio", "Аудио", "mp3 wav flac aac ogg wma m4a"),
    ("temp", "Временные и служебные", "tmp temp bak ~* thumbs.db desktop.ini"),
    ("images", "Образы дисков и ВМ", "iso img vhd vhdx vmdk"),
    ("archives", "Архивы", "zip rar 7z tar gz"),
    ("installers", "Установщики", "exe msi"),
    ("raw", "Фото RAW", "cr2 nef arw dng"),
    # ярлыки Google Документов/Таблиц: это ссылки на облако, robocopy их не читает (ERROR 1)
    ("gdrive", "Ярлыки Google Диска", "gdoc gsheet gslides gform gsite gdraw gmap gtable gjam gscript"),
]
GROUPS_ON_BY_DEFAULT = ("video", "gdrive")
ERRORS_SHOWN = 20  # сколько не скопированных файлов перечислять в журнале
APP_TITLE = "Простой Бэкап"
ERRORS_FILE = "ошибки.log"
ERROR_MARKERS = ("ОШИБК", "НЕ ЗАПУЩЕНО", "ПРОПУСК", "ВНИМАНИЕ", "неполная")

DEFAULT_CONFIG = {
    # [{"path": "G:\\My Drive", "name": "My Drive", "folders": [отмеченные], "known": [все, что видел пользователь]}]
    "sources": [],
    "exclude_dirs": [],          # полные пути папок, которые не копировать
    "skip_video": True,
    "video_ext": EXCLUDE_GROUPS[0][2],
    **{"skip_" + k: k in GROUPS_ON_BY_DEFAULT for k, _, _ in EXCLUDE_GROUPS[1:]},
    **{k + "_ext": ext for k, _, ext in EXCLUDE_GROUPS[1:]},
    "own_ext": "",               # свои расширения, работают отдельно от групп
    # 3. Куда копировать и когда
    "dest": "",
    "name_prefix": PREFIX,       # название копии: <name_prefix>ГГГГ-ММ-ДД
    "source_subfolder": False,   # True: <копия>\<источник>\<папка>; False: <копия>\<папка>
    "log_dir": "",               # пусто = <Бэкап в>\logs
    "log_keep_days": 30,         # журналы старше N дней удаляются после каждого запуска
    "keep_days": 7,
    "resume_on_logon": True,     # после входа в Windows докопировать прерванную или пропущенную копию
    "copy_schedule": False,
    "copy_days": [0, 1, 2, 3, 4, 5, 6],   # 0 = понедельник
    "copy_time": "02:00",
    # 4. Что архивировать
    "archive_enabled": False,
    "archive_mode": "latest",    # latest | weekday | date
    "archive_weekday": 4,        # для weekday: 4 = пятница
    "archive_date": "",          # для date: ГГГГ-ММ-ДД
    "archive_incomplete": False, # архивировать и неполные копии (с ошибками копирования)
    "archive_schedule": False,
    "archive_days": [5],
    "archive_time": "05:00",
    # 5. Куда отправить архив
    "archive_dest": "",
    "archive_layout": "year",    # year: <год>\<копия>; month: <год>\<ММ. Месяц>\<копия>; flat: <копия>
    "sevenzip": "",              # пусто = найти автоматически
    # 6. Программа
    "app_title": APP_TITLE,      # название программы в окне, шапке, уведомлениях
    "tray_tip": "",              # подсказка при наведении на значок в трее; пусто = без подсказки
    "password_enabled": True,
    "tray_enabled": True,
    "background": True,
    "autostart": True,
    # Защита (заполняется при установке; см. security.py)
    "machine": "",               # компьютер, на котором программа установлена
    "password": None,            # {"salt", "hash"}
    "recovery": None,            # {"salt", "hash"} кода восстановления
}


# ---------------------------------------------------------------- файлы настроек
def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        merged = json.loads(json.dumps(default))
        merged.update(data)
        return merged
    except (OSError, ValueError):
        return json.loads(json.dumps(default))


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load_config():
    """Настройки + cfg["_status"]: 'new' / 'tampered' / 'ok' (см. security.status)."""
    import security
    try:
        with open(config_file(), encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        raw = {}
    status = security.status(raw) if raw else "new"
    cfg = load_json(config_file(), DEFAULT_CONFIG)
    cfg["_status"] = status
    if "schedule_enabled" in cfg:  # настройки версии 1.0.0
        cfg["copy_schedule"] = cfg.pop("schedule_enabled")
        cfg["copy_time"] = cfg.pop("schedule_time", cfg["copy_time"])
    return cfg


def save_config(cfg):
    """Сохраняет настройки с подписью: правку файла вручную программа заметит."""
    import security
    data = {k: v for k, v in cfg.items() if not k.startswith("_")}
    data["_sig"] = security.sign(data)
    save_json(config_file(), data)
    cfg["_status"] = security.status(data)


STATE_DEFAULT = {"copies": {}, "last_copy": "", "last_archive": ""}


def load_state():
    st = load_json(state_file(), STATE_DEFAULT)
    if st.get("last_ok") and st["last_ok"] not in st["copies"]:  # состояние версии 1.0.0
        st["copies"][st["last_ok"]] = {"status": "OK", "archived": ""}
    return st


def update_state(fn):
    st = load_state()
    fn(st)
    save_json(state_file(), st)
    return st


# ---------------------------------------------------------------- помощники
def norm(p):
    return os.path.normpath(p.strip()) if p and p.strip() else ""


def same_or_inside(path, parent):
    path, parent = os.path.normcase(norm(path)), os.path.normcase(norm(parent))
    return path == parent or path.startswith(parent.rstrip("\\/") + os.sep)


def list_subfolders(path):
    try:
        return sorted((e.name for e in os.scandir(path) if e.is_dir() and not e.name.startswith("$")),
                      key=str.lower)
    except OSError:
        return []


def source_name(path, taken):
    """Имя подпапки для источника: «My Drive», для корня диска «Диск_G»."""
    p = norm(path).rstrip("\\/")
    if len(p) == 2 and p[1] == ":":
        base = "Диск_" + p[0].upper()
    else:
        base = os.path.basename(p) or "Источник"
    name, i = base, 2
    while name.lower() in (t.lower() for t in taken):
        name, i = "%s_%d" % (base, i), i + 1
    return name


def find_7z(cfg):
    cands = [cfg.get("sevenzip", "")]
    for env in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        if os.environ.get(env):
            cands.append(os.path.join(os.environ[env], "7-Zip", "7z.exe"))
    cands += [shutil.which("7z") or "", shutil.which("7z.exe") or ""]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return ""


def fmt_date(d):
    """2026-11-28 -> 28.11.2026 (пт)"""
    try:
        x = dt.datetime.strptime(d, "%Y-%m-%d").date()
        return "%s (%s)" % (x.strftime("%d.%m.%Y"), DAYS[x.weekday()].lower())
    except ValueError:
        return d


def copy_name(cfg, date):
    return (cfg.get("name_prefix") or "") + date


def copy_dirs(cfg, state=None):
    """{дата: имя папки} копий в папке бэкапа. Узнаёт и копии со старым названием:
    программа помнит имя папки каждой своей копии, а «full_ДАТА» узнаёт всегда."""
    state = state or load_state()
    result = {}
    for name in list_subfolders(cfg["dest"]) if cfg["dest"] else []:
        date = name[-10:]
        try:
            dt.datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            continue
        known = {copy_name(cfg, date), PREFIX + date, state["copies"].get(date, {}).get("dir", "")}
        if name in known and (date not in result or name == copy_name(cfg, date)):
            result[date] = name
    return result


def copy_dir(cfg, date, state=None):
    name = copy_dirs(cfg, state).get(date) or copy_name(cfg, date)
    return os.path.join(cfg["dest"], name)


def copies_on_disk(cfg, state=None):
    """Даты копий, которые есть в папке бэкапа."""
    return sorted(copy_dirs(cfg, state))


def log_dir(cfg):
    if cfg.get("log_dir"):
        return cfg["log_dir"]
    return os.path.join(cfg["dest"], "logs") if cfg["dest"] else os.path.join(app_dir(), "logs")


def good_copies(cfg, state):
    """Копии, которые есть на диске и завершились без ошибок."""
    return [d for d in copies_on_disk(cfg, state) if state["copies"].get(d, {}).get("status") == "OK"]


def is_good(state, date):
    return state["copies"].get(date, {}).get("status") == "OK"


def choose_copy(cfg, state):
    """Какую копию архивировать. Возвращает (дата или None, пояснение).
    archive_incomplete: неполные копии (с ошибками копирования) тоже подходят."""
    any_ = bool(cfg.get("archive_incomplete"))
    if any_:
        ok = [d for d in copies_on_disk(cfg, state)
              if state["copies"].get(d, {}).get("status") != "ВЫПОЛНЯЕТСЯ"]
        word = ""
    else:
        ok = good_copies(cfg, state)
        word = "удачная "
    mode = cfg["archive_mode"]
    if mode == "weekday":
        wd = int(cfg["archive_weekday"])
        cand = [d for d in ok if dt.datetime.strptime(d, "%Y-%m-%d").weekday() == wd]
        if not cand:
            return None, "нет %sкопии за %s" % ("удачной " if word else "", DAYS_FULL[wd])
        return cand[-1], "последняя %sкопия за %s" % (word, DAYS_FULL[wd])
    if mode == "date":
        d = cfg["archive_date"]
        if not d:
            return None, "не выбрана дата копии"
        if d not in ok:
            return None, ("копии за %s нет" if any_ else "копии за %s нет или она завершилась с ошибкой") % fmt_date(d)
        return d, "выбранная копия"
    if not ok:
        return None, "нет ни одной %sкопии" % ("удачной " if word else "")
    return ok[-1], "последняя %sкопия" % word


def check_copy_config(cfg):
    problems = []
    if not cfg["sources"]:
        problems.append("Добавьте хотя бы один источник.")
    elif not any(s["folders"] for s in cfg["sources"]):
        problems.append("Отметьте хотя бы одну папку для копирования.")
    if not cfg["dest"]:
        problems.append("Выберите, куда копировать («Бэкап в»).")
    else:
        for s in cfg["sources"]:
            if same_or_inside(cfg["dest"], s["path"]):
                problems.append("Папка бэкапа не может быть внутри источника %s." % s["path"])
    if cfg["copy_schedule"] and not cfg["copy_days"]:
        problems.append("Для расписания копирования отметьте хотя бы один день.")
    bad = [ch for ch in cfg.get("name_prefix", "") if ch in BAD_NAME_CHARS]
    if bad:
        problems.append("В названии копии нельзя использовать символы: %s" % " ".join(sorted(set(bad))))
    if not cfg.get("source_subfolder"):
        seen = {}
        for s in cfg["sources"]:
            for f in s["folders"]:
                k = f.lower()
                if k in seen and seen[k] != s["path"]:
                    problems.append("Папка «%s» отмечена в двух источниках (%s и %s). Включите «Создавать папку "
                                    "источника в копии» или снимите одну галочку." % (f, seen[k], s["path"]))
                seen[k] = s["path"]
    return problems


def check_archive_config(cfg):
    problems = []
    if not cfg["dest"]:
        problems.append("Не указана папка с копиями («Бэкап в»).")
    if not cfg["archive_dest"]:
        problems.append("Выберите, куда отправлять архив.")
    elif cfg["dest"] and (same_or_inside(cfg["archive_dest"], cfg["dest"])):
        problems.append("Папка архивов не может быть внутри папки бэкапа.")
    if not find_7z(cfg):
        problems.append("Не найден 7-Zip. Установите его с 7-zip.org или укажите 7z.exe.")
    if cfg["archive_mode"] == "date" and not cfg["archive_date"]:
        problems.append("Выберите, какую копию архивировать.")
    if cfg["archive_schedule"] and not cfg["archive_days"]:
        problems.append("Для расписания архивации отметьте хотя бы один день.")
    return problems


# ---------------------------------------------------------------- журнал
class Log:
    KINDS = {"copy": "Копирование", "archive": "Архивация"}

    def __init__(self, log_dir, kind, sink=None):
        self.sink, self.path, self.robocopy_log, self.errors_path = sink, None, None, None
        self.kind = self.KINDS.get(kind, kind)
        self.failed = []  # [(путь, причина)] не скопированные файлы и папки
        stamp = dt.datetime.now().strftime("%Y-%m-%d_%H-%M")
        try:
            os.makedirs(log_dir, exist_ok=True)
            self.path = os.path.join(log_dir, "%s_%s.log" % (kind, stamp))
            self.errors_path = os.path.join(log_dir, ERRORS_FILE)
            self.robocopy_log = os.path.join(log_dir, "robocopy_%s.log" % stamp)
        except OSError as e:
            self.write("ВНИМАНИЕ: не удалось создать папку журналов %s: %s" % (log_dir, e))

    def write(self, msg):
        line = "[%s] %s" % (dt.datetime.now().strftime("%d.%m %H:%M:%S"), msg)
        if self.sink:
            self.sink(line)
        elif sys.stdout:
            print(line)
        if self.path:
            try:
                with open(self.path, "a", encoding="utf-8-sig") as f:
                    f.write(line + "\n")
            except OSError:
                pass
        if any(m in msg for m in ERROR_MARKERS):
            self.error_only(msg)

    def error_only(self, msg):
        """Строка только в ошибки.log (не в окно и не в обычный журнал)."""
        if self.errors_path:
            # все ошибки и предупреждения ещё и в один общий файл
            try:
                new = not os.path.exists(self.errors_path)
                with open(self.errors_path, "a", encoding="utf-8-sig" if new else "utf-8") as f:
                    f.write("[%s] %s: %s  (журнал: %s)\n" % (dt.datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
                                                            self.kind, msg.strip(), os.path.basename(self.path)))
            except OSError:
                pass


LOG_NAME = re.compile(r"^(copy|archive|robocopy)_(\d{4}-\d{2}-\d{2})_\d{2}-\d{2}\.log$")


def cleanup_logs(cfg, days=None, keep=(), everything=False):
    """Удаляет журналы этой программы старше N дней (или все). Другие файлы не трогает.
    Из ошибки.log убираются строки старше N дней. Возвращает число удалённых файлов."""
    folder = log_dir(cfg)
    if not os.path.isdir(folder):
        return 0
    days = int(cfg.get("log_keep_days") or 0) if days is None else days
    if not everything and days <= 0:
        return 0
    cutoff = dt.date.today() - dt.timedelta(days=days)
    keep = {os.path.normcase(os.path.abspath(k)) for k in keep if k}
    removed = 0
    for name in os.listdir(folder):
        full = os.path.join(folder, name)
        if os.path.normcase(os.path.abspath(full)) in keep:
            continue
        m = LOG_NAME.match(name)
        if m:
            try:
                old = dt.datetime.strptime(m.group(2), "%Y-%m-%d").date() < cutoff
            except ValueError:
                continue
            if everything or old:
                try:
                    os.remove(full)
                    removed += 1
                except OSError:
                    pass
        elif name == ERRORS_FILE:
            try:
                if everything:
                    os.remove(full)
                    removed += 1
                    continue
                with open(full, encoding="utf-8-sig") as f:
                    lines = f.readlines()
                kept = []
                for line in lines:
                    mm = re.match(r"^\[(\d{2})\.(\d{2})\.(\d{4})", line)
                    if mm and dt.date(int(mm.group(3)), int(mm.group(2)), int(mm.group(1))) < cutoff:
                        continue
                    kept.append(line)
                if len(kept) != len(lines):
                    with open(full, "w", encoding="utf-8-sig") as f:
                        f.writelines(kept)
            except (OSError, ValueError):
                pass
    return removed


def tidy_logs(cfg, log):
    try:
        cleanup_logs(cfg, keep=(log.path, log.robocopy_log, log.errors_path))
    except Exception as e:
        log.write("Не удалось удалить старые журналы: %r" % e)


def make_log(cfg, kind, sink):
    return Log(log_dir(cfg), kind, sink)


def run_cmd(args, stop):
    """Запускает программу и ждёт. Возвращает код выхода, -1 если нажали «Стоп»."""
    p = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    while True:
        try:
            return p.wait(timeout=1)
        except subprocess.TimeoutExpired:
            if stop.is_set():
                p.kill()
                p.wait()
                return -1


class Stopped(Exception):
    pass


# ---------------------------------------------------------------- блокировка: копия и архив по очереди
def try_lock(name="running.lock"):
    os.makedirs(app_dir(), exist_ok=True)
    try:
        f = open(os.path.join(app_dir(), name), "w")
    except OSError:
        return None
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def is_busy():
    """Идёт ли сейчас копирование или архивация (в любом процессе)."""
    lock = try_lock()
    if lock:
        release_lock(lock)
        return False
    return True


def wait_lock(log, stop):
    """Ждёт, пока закончится другое копирование или архивация."""
    lock = try_lock()
    if lock:
        return lock
    log.write("Сейчас идёт другое копирование или архивация. Жду, пока закончится...")
    waited = 0
    while waited < LOCK_WAIT_MAX:
        if stop.is_set():
            raise Stopped
        time.sleep(LOCK_POLL)
        waited += LOCK_POLL
        lock = try_lock()
        if lock:
            log.write("Дождался, начинаю.")
            return lock
    return None


def release_lock(f):
    if not f:
        return
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        f.close()
    except OSError:
        pass


# ---------------------------------------------------------------- копирование
def ext_patterns(text):
    """«mp3, .wav *.ogg thumbs.db ~*» -> ["*.mp3", "*.wav", "*.ogg", "thumbs.db", "~*"]."""
    out = []
    for t in (text or "").replace(",", " ").replace(";", " ").split():
        t = t.strip()
        if t.startswith("*."):
            t = t[2:]
        t = t.lstrip(".")
        if not t:
            continue
        pat = t if ("." in t or "*" in t or "?" in t or "~" in t) else "*." + t
        if pat.lower() not in (x.lower() for x in out):
            out.append(pat)
    return out


def exclude_patterns(cfg):
    text = [cfg.get(k + "_ext", "") for k, _, _ in EXCLUDE_GROUPS if cfg.get("skip_" + k)]
    return ext_patterns(" ".join(text + [cfg.get("own_ext", "")]))


def _oem_codec():
    if os.name == "nt":
        try:
            import ctypes
            return "cp%d" % ctypes.windll.kernel32.GetOEMCP()
        except Exception:
            pass
    return "cp866"


def robocopy_errors(path, offset=0):
    """Не скопированные файлы из журнала robocopy (начиная с offset): [(путь, причина)], без повторов."""
    try:
        with open(path, "rb") as f:
            f.seek(offset)
            data = f.read()
    except OSError:
        return []
    if data.count(b"\x00") > len(data) // 4:      # /UNILOG: UTF-16
        if data[:2] == b"\xff\xfe":
            data = data[2:]
        text = data.decode("utf-16-le", "replace")
    else:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode(_oem_codec(), "replace")
    lines = [l.strip() for l in text.splitlines()]
    out, seen = [], set()
    for i, line in enumerate(lines):
        m = re.search(r"(?:ERROR|ОШИБКА)\s+(\d+)\s+\(0x[0-9A-Fa-f]+\)\s+(.*)", line)
        if not m:
            continue
        what = m.group(2)
        for word in ("Copying File ", "Copying Directory ", "Копирование файла ", "Копирование папки "):
            if word in what:
                what = what.split(word, 1)[1]
                break
        reason = next((l for l in lines[i + 1:i + 3] if l), "")
        reason = "%s (код %s)" % (reason, m.group(1)) if reason else "код %s" % m.group(1)
        if what.lower() not in seen:
            seen.add(what.lower())
            out.append((what, reason))
    return out


def copy_folders(cfg, log, stop, dest):
    log.write("Копирование в %s" % dest)
    exts = exclude_patterns(cfg)
    if exts:
        log.write("Не копирую файлы: %s" % " ".join(exts))
    jobs, errors = [], 0
    for s in cfg["sources"]:
        if not s["folders"]:
            continue
        if not os.path.isdir(s["path"]):
            log.write("ОШИБКА: источник недоступен: %s" % s["path"])
            log.failed.append((s["path"], "источник недоступен"))
            errors += 1
            continue
        known = {k.lower() for k in s.get("known", [])} | {f.lower() for f in s["folders"]}
        for new in list_subfolders(s["path"]):
            if new.lower() not in known:
                log.write("ВНИМАНИЕ: в %s найдена новая папка «%s». Она не копируется, пока вы её не отметите."
                          % (s["path"], new))
        jobs += [(s, f) for f in s["folders"]]

    for i, (s, folder) in enumerate(jobs, 1):
        if stop.is_set():
            raise Stopped
        src = os.path.join(s["path"], folder)
        if not os.path.isdir(src):
            log.write("ОШИБКА: папка не найдена: %s" % src)
            log.failed.append((src, "папка не найдена"))
            errors += 1
            continue
        if any(same_or_inside(src, x) for x in cfg["exclude_dirs"]):
            log.write("Пропуск «%s»: папка целиком в исключениях" % folder)
            continue
        log.write("Копирую «%s» (%d из %d)..." % (folder, i, len(jobs)))
        target = os.path.join(dest, s["name"], folder) if cfg.get("source_subfolder") else os.path.join(dest, folder)
        args = ["robocopy", src, target,
                "/MIR", "/Z", "/DCOPY:T", "/R:2", "/W:5", "/NP", "/XJ"]
        if exts:
            args += ["/XF"] + exts
        xd = [norm(x) for x in cfg["exclude_dirs"] if same_or_inside(x, src)]
        if xd:
            args += ["/XD"] + xd
        if log.robocopy_log:
            args.append("/UNILOG+:" + log.robocopy_log)
        try:
            offset = os.path.getsize(log.robocopy_log) if log.robocopy_log else 0
        except OSError:
            offset = 0
        rc = run_cmd(args, stop)
        if rc < 0:
            raise Stopped
        if rc >= 8:
            log.write("  ОШИБКА robocopy, код %d. Подробности: %s" % (rc, log.robocopy_log))
            errors += 1
            failed = robocopy_errors(log.robocopy_log, offset) if log.robocopy_log else []
            log.failed += failed
            for path, reason in failed[:ERRORS_SHOWN]:
                log.write("    ОШИБКА файла: %s — %s" % (path, reason))
            for path, reason in failed[ERRORS_SHOWN:]:   # остальные — только в ошибки.log
                log.error_only("    ОШИБКА файла: %s — %s" % (path, reason))
            if len(failed) > ERRORS_SHOWN:
                log.write("    ...и ещё %d файлов, все перечислены в %s" % (len(failed) - ERRORS_SHOWN, ERRORS_FILE))
        else:
            log.write("  OK")
    if errors:
        log.write("Копирование завершено с ошибками: %d" % errors)
        return False
    log.write("Копирование успешно.")
    return True


def cleanup(cfg, log, today):
    """Удаляет копии старше N дней. Не трогает последнюю удачную и копию, которая ждёт архивации."""
    days = int(cfg["keep_days"])
    state = load_state()
    ok = good_copies(cfg, state)
    keep = set(ok[-1:])
    if cfg["archive_enabled"]:
        pending, _ = choose_copy(cfg, state)
        if pending and not state["copies"].get(pending, {}).get("archived"):
            keep.add(pending)
    log.write("Удаление копий старше %d дн. Сохраняются: %s" % (days, ", ".join(fmt_date(d) for d in sorted(keep)) or "-"))
    errors = 0
    dirs = copy_dirs(cfg, state)
    for d in sorted(dirs):
        if d in keep or (today - dt.datetime.strptime(d, "%Y-%m-%d").date()).days <= days:
            continue
        path = os.path.join(cfg["dest"], dirs[d])
        shutil.rmtree(path, ignore_errors=True)
        if os.path.exists(path):
            log.write("  ОШИБКА: не удалось удалить %s" % path)
            errors += 1
        else:
            log.write("  Удалена копия %s" % fmt_date(d))
            update_state(lambda st: st["copies"].pop(d, None))
    return errors == 0


def run_copy(cfg, sink=None, stop=None, date=None):
    """Копирование + удаление старых копий. True, если всё без ошибок.
    date: докопировать копию за этот день (в ту же папку) вместо сегодняшней."""
    stop = stop or threading.Event()
    log = make_log(cfg, "copy", sink)
    log.write("Простой Бэкап %s — КОПИРОВАНИЕ" % __version__)
    problems = check_copy_config(cfg)
    if problems:
        for p in problems:
            log.write("НЕ ЗАПУЩЕНО: " + p)
        return False
    lock, ok, today = None, False, None
    try:
        lock = wait_lock(log, stop)
        if not lock:
            log.write("ОШИБКА: не дождался окончания другого процесса.")
            return False
        now = dt.datetime.now()
        today = date or now.strftime("%Y-%m-%d")
        layout = "source" if cfg.get("source_subfolder") else "flat"
        prev_dir = load_state()["copies"].get(today, {}).get("dir")
        name = prev_dir if date and prev_dir else copy_name(cfg, today)
        backup_dir = os.path.join(cfg["dest"], name)
        prev = load_state()["copies"].get(today, {})
        if os.path.isdir(backup_dir) and prev.get("dir") == name and prev.get("layout", "source") != layout:
            log.write("Структура папок изменилась: сегодняшняя копия будет сделана заново.")
            shutil.rmtree(backup_dir, ignore_errors=True)
        info = {"status": "ВЫПОЛНЯЕТСЯ", "archived": "", "dir": name, "layout": layout}
        update_state(lambda st: st["copies"].__setitem__(today, dict(info)))
        os.makedirs(backup_dir, exist_ok=True)
        ok = copy_folders(cfg, log, stop, backup_dir)
        info["status"] = "OK" if ok else "ОШИБКА"
        if not ok:
            info["failed_count"] = len(log.failed)
            info["failed"] = [list(x) for x in log.failed[:ERRORS_SHOWN]]
        update_state(lambda st: st["copies"].__setitem__(today, dict(info)))
        if ok:
            ok = cleanup(cfg, log, now.date())
        else:
            log.write("Копия неполная: она не будет архивироваться, старые копии не удаляются.")
    except Stopped:
        log.write("Остановлено пользователем.")
        ok = False
    except Exception as e:  # непредвиденная ошибка должна попасть в журнал
        log.write("НЕПРЕДВИДЕННАЯ ОШИБКА: %r" % e)
        ok = False
    finally:
        if today:
            def fin(st):
                if st["copies"].get(today, {}).get("status") == "ВЫПОЛНЯЕТСЯ":
                    st["copies"][today]["status"] = "ОШИБКА"
            update_state(fin)
        update_state(lambda st: st.__setitem__(
            "last_copy", "%s — %s" % (dt.datetime.now().strftime("%d.%m.%Y %H:%M"), "OK" if ok else "ОШИБКА")))
        if lock:
            tidy_logs(cfg, log)
        release_lock(lock)
    log.write("ГОТОВО: копирование успешно." if ok else "ГОТОВО С ОШИБКАМИ. Журнал: %s" % log.path)
    return ok


# ---------------------------------------------------------------- архивация
MONTHS = ["Yanvar", "Fevral", "Mart", "Aprel", "May", "Iyun", "Iyul", "Avqust", "Sentyabr", "Oktyabr", "Noyabr",
          "Dekabr"]
ARCHIVE_LAYOUTS = [("year", "По годам"), ("month", "По годам и месяцам"), ("flat", "Без папок")]


def archive_target(cfg, date, copy_name_):
    """Папка архива копии: по дате копии, а не по дню архивации."""
    base = cfg["archive_dest"]
    layout = cfg.get("archive_layout", "year")
    if layout == "flat":
        return os.path.join(base, copy_name_)
    year = os.path.join(base, date[:4])
    if layout != "month":
        return os.path.join(year, copy_name_)
    mm = date[5:7]
    month = "%s. %s" % (mm, MONTHS[int(mm) - 1])
    for name in list_subfolders(year) if os.path.isdir(year) else []:  # своя папка месяца уже есть — в неё
        if re.match(r"^0?%d\D" % int(mm), name) or name == mm:
            month = name
            break
    return os.path.join(year, month, copy_name_)


def archive_copy(cfg, log, stop, date):
    seven = find_7z(cfg)
    state = load_state()
    src_dir = copy_dir(cfg, date, state)
    target = archive_target(cfg, date, os.path.basename(src_dir))
    log.write("Архивирую копию %s в %s" % (fmt_date(date), target))
    try:
        os.makedirs(target, exist_ok=True)
    except OSError as e:
        log.write("ОШИБКА: не удалось создать %s. Подключён ли диск? (%s)" % (target, e))
        return False
    done = os.path.join(target, DONE_FILE)
    if os.path.exists(done):
        os.remove(done)  # архив переделывается: пока не готов, отметки нет
    if state["copies"].get(date, {}).get("layout", "source") == "source":  # <копия>\<источник>\<папка>
        jobs = [(s, f) for s in list_subfolders(src_dir) for f in list_subfolders(os.path.join(src_dir, s))]
    else:                                                                  # <копия>\<папка>
        jobs = [("", f) for f in list_subfolders(src_dir)]
    if not jobs:
        log.write("ОШИБКА: в копии нет папок.")
        return False
    errors, made = 0, []
    for i, (src_name, folder) in enumerate(jobs, 1):
        if stop.is_set():
            raise Stopped
        out_dir = os.path.join(target, src_name)
        os.makedirs(out_dir, exist_ok=True)
        final = os.path.join(out_dir, folder + ".7z")
        tmp = final + ".tmp"
        if os.path.exists(tmp):
            os.remove(tmp)
        log.write("Архивирую «%s» (%d из %d)..." % (folder, i, len(jobs)))
        rc = run_cmd([seven, "a", "-t7z", "-y", tmp, os.path.join(src_dir, src_name, folder, "*")], stop)
        if rc < 0:
            raise Stopped
        if rc not in (0, 1):  # 1 = предупреждение 7-Zip, архив создан
            log.write("  ОШИБКА 7-Zip, код %d. Архив не отправлен." % rc)
            errors += 1
            _remove(tmp)
            continue
        log.write("  проверяю архив...")
        rc_t = run_cmd([seven, "t", "-t7z", tmp], stop)
        if rc_t < 0:
            raise Stopped
        if rc_t != 0:
            log.write("  ОШИБКА проверки архива, код %d. Архив не отправлен." % rc_t)
            errors += 1
            _remove(tmp)
            continue
        os.replace(tmp, final)  # только проверенный архив получает настоящее имя
        made.append(os.path.join(src_name, folder + ".7z"))
        log.write("  OK, архив проверен" + (" (с предупреждениями 7-Zip)" if rc == 1 else ""))
    if errors:
        log.write("Архивация завершена с ошибками: %d. Файл %s не создан." % (errors, DONE_FILE))
        return False
    info = state["copies"].get(date, {})
    warn = ""
    if info.get("status") != "OK":
        n = info.get("failed_count")
        warn = "ВНИМАНИЕ: копия была неполной%s.\n" % (" (не скопировано: %d)" % n if n else "")
        for path, reason in info.get("failed", []):
            warn += "  %s — %s\n" % (path, reason)
        if n and n > len(info.get("failed", [])):
            warn += "  и ещё %d, все перечислены в ошибки.log\n" % (n - len(info.get("failed", [])))
        warn += "\n"
    with open(done, "w", encoding="utf-8-sig") as f:
        f.write("Архив копии %s полностью готов и проверен.\nСоздан: %s\nПростой Бэкап %s\n\n%s%s\n" % (
            fmt_date(date), dt.datetime.now().strftime("%d.%m.%Y %H:%M"), __version__, warn, "\n".join(made)))
    log.write("Архивация успешна, все архивы проверены. Создан %s." % DONE_FILE)
    return True


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def run_archive(cfg, sink=None, stop=None, manual=True):
    """Архивация выбранной копии. manual=False (по расписанию): уже заархивированная копия пропускается."""
    stop = stop or threading.Event()
    log = make_log(cfg, "archive", sink)
    log.write("Простой Бэкап %s — АРХИВАЦИЯ" % __version__)
    problems = check_archive_config(cfg)
    if problems:
        for p in problems:
            log.write("НЕ ЗАПУЩЕНО: " + p)
        return False
    lock, ok = None, False
    try:
        lock = wait_lock(log, stop)  # если идёт копирование — ждём его конца
        if not lock:
            log.write("ОШИБКА: не дождался окончания копирования.")
            return False
        state = load_state()
        date, why = choose_copy(cfg, state)
        if not date:
            log.write("ПРОПУСК: %s. Архивировать нечего." % why)
            ok = False
        elif not manual and state["copies"].get(date, {}).get("archived"):
            log.write("Копия %s уже заархивирована %s, пропуск." % (fmt_date(date), state["copies"][date]["archived"]))
            ok = True
        else:
            log.write("Выбрана копия %s: %s." % (fmt_date(date), why))
            update_state(lambda st: st.__setitem__("archive_running", date))
            if not is_good(state, date):
                n = state["copies"].get(date, {}).get("failed_count")
                log.write("ВНИМАНИЕ: архивируется неполная копия %s%s." % (
                    fmt_date(date), " (не скопировано: %d)" % n if n else ""))
            ok = archive_copy(cfg, log, stop, date)
            if ok:
                stamp = dt.datetime.now().strftime("%d.%m.%Y %H:%M")
                update_state(lambda st: st["copies"].setdefault(date, {"status": "OK"}).__setitem__("archived", stamp))
    except Stopped:
        log.write("Остановлено пользователем. Недоделанный архив не отправлен.")
        ok = False
    except Exception as e:
        log.write("НЕПРЕДВИДЕННАЯ ОШИБКА: %r" % e)
        ok = False
    finally:
        update_state(lambda st: st.__setitem__(
            "last_archive", "%s — %s" % (dt.datetime.now().strftime("%d.%m.%Y %H:%M"), "OK" if ok else "ОШИБКА")))
        if lock:
            update_state(lambda st: st.pop("archive_running", None))
        if lock:
            tidy_logs(cfg, log)
        release_lock(lock)
    log.write("ГОТОВО: архивация успешна." if ok else "ГОТОВО С ОШИБКАМИ. Журнал: %s" % log.path)
    return ok


# ---------------------------------------------------------------- после входа в Windows
def last_scheduled(days, hhmm, now):
    """Последний момент по расписанию (дни недели + время), не позже now. None, если дней нет."""
    if not days:
        return None
    h, m = (int(x) for x in hhmm.split(":"))
    for back in range(0, 8):
        d = now.date() - dt.timedelta(days=back)
        moment = dt.datetime(d.year, d.month, d.day, h, m)
        if d.weekday() in days and moment <= now:
            return moment
    return None


def stamp_time(text):
    """«28.11.2026 02:00 — OK» -> datetime или None."""
    try:
        return dt.datetime.strptime((text or "")[:16], "%d.%m.%Y %H:%M")
    except ValueError:
        return None


def resume_plan(cfg, state, now):
    """Что сделать после входа в Windows: (дата прерванной копии или None, нужна ли копия, нужна ли архивация,
    пояснения). Вызывается, когда другого копирования/архивации нет."""
    notes = []
    copies = state["copies"]
    running = [d for d, i in copies.items() if i.get("status") == "ВЫПОЛНЯЕТСЯ"]
    resume_date = None
    if running:
        latest = max(copies)
        if latest in running:
            resume_date = latest
            notes.append("копия за %s была прервана" % fmt_date(latest))
    need_copy = bool(resume_date)
    if not need_copy and cfg["copy_schedule"]:
        moment = last_scheduled(cfg["copy_days"], cfg["copy_time"], now)
        last = stamp_time(state.get("last_copy"))
        if moment and (last is None or last < moment):
            need_copy = True
            notes.append("копия по расписанию %s не была сделана" % moment.strftime("%d.%m %H:%M"))
    need_archive = False
    if cfg["archive_enabled"]:
        if state.get("archive_running"):
            need_archive = True
            notes.append("архивация копии за %s была прервана" % fmt_date(state["archive_running"]))
        elif cfg["archive_schedule"]:
            moment = last_scheduled(cfg["archive_days"], cfg["archive_time"], now)
            last = stamp_time(state.get("last_archive"))
            if moment and (last is None or last < moment):
                need_archive = True
                notes.append("архивация по расписанию %s не была сделана" % moment.strftime("%d.%m %H:%M"))
    return resume_date, need_copy, need_archive, notes


def wait_sources(cfg, log, stop):
    waited = 0
    while True:
        missing = [s["path"] for s in cfg["sources"] if s["folders"] and not os.path.isdir(s["path"])]
        if not missing or waited >= RESUME_SOURCE_WAIT:
            return not missing
        if waited == 0:
            log.write("Источник пока недоступен (%s), жду до %d мин..." % (", ".join(missing), RESUME_SOURCE_WAIT // 60))
        if stop.wait(RESUME_POLL):
            raise Stopped
        waited += RESUME_POLL


def run_resume(cfg, sink=None, stop=None, now=None, delay=None):
    """После входа в Windows: докопировать прерванную копию, сделать пропущенную по расписанию,
    так же с архивацией. True, если делать ничего не пришлось или всё прошло успешно."""
    stop = stop or threading.Event()
    if not cfg.get("resume_on_logon", True):
        return True
    if stop.wait(RESUME_DELAY if delay is None else delay):
        return False
    # если сейчас что-то идёт (например, Windows сам запустил пропущенную задачу) — дождаться и проверить снова
    while is_busy():
        if stop.wait(LOCK_POLL):
            return False
    state = load_state()
    resume_date, need_copy, need_archive, notes = resume_plan(cfg, state, now or dt.datetime.now())
    if not (need_copy or need_archive):
        return True
    log = make_log(cfg, "copy" if need_copy else "archive", sink)
    log.write("Простой Бэкап %s — ПОСЛЕ ВХОДА В WINDOWS: %s." % (__version__, "; ".join(notes)))
    text = ("Докопирую прерванную копию за %s" % fmt_date(resume_date) if resume_date else
            "Делаю пропущенную копию" if need_copy else "Делаю пропущенную архивацию")
    update_state(lambda st: st.__setitem__("notice", "%s|%s" % (dt.datetime.now().isoformat(), text)))
    ok = True
    try:
        if need_copy:
            wait_sources(cfg, log, stop)
            ok = run_copy(cfg, sink, stop, date=resume_date)
        if need_archive:
            ok = run_archive(cfg, sink, stop, manual=False) and ok
    except Stopped:
        return False
    return ok


# ---------------------------------------------------------------- Планировщик заданий
def self_command(flag):
    if getattr(sys, "frozen", False):
        return sys.executable, flag
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return (pyw if os.path.isfile(pyw) else sys.executable), '"%s" %s' % (os.path.abspath(__file__), flag)


def powershell(script):
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                           capture_output=True, creationflags=NO_WINDOW)
    except OSError as e:
        return False, str(e)
    return r.returncode == 0, (r.stdout + r.stderr).decode("cp866", errors="replace").strip()


def q(s):
    return "'" + s.replace("'", "''") + "'"


def ps_register(name, flag, days, hhmm):
    exe, args = self_command(flag)
    return (
        "$a=New-ScheduledTaskAction -Execute %s -Argument %s;"
        "$t=New-ScheduledTaskTrigger -Weekly -DaysOfWeek %s -At %s;"
        # StartWhenAvailable: если компьютер был выключен в это время — запустить, когда включат
        "$s=New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew "
        "-ExecutionTimeLimit (New-TimeSpan -Hours 24);"
        "Register-ScheduledTask -TaskName %s -Action $a -Trigger $t -Settings $s -Force | Out-Null;"
        % (q(exe), q(args), ",".join(DAYS_PS[d] for d in sorted(days)), q(hhmm), q(name)))


def ps_unregister(name):
    return "Unregister-ScheduledTask -TaskName %s -Confirm:$false -ErrorAction SilentlyContinue;" % q(name)


def ps_register_logon(name, flag):
    exe, args = self_command(flag)
    return (
        "$a=New-ScheduledTaskAction -Execute %s -Argument %s;"
        "$t=New-ScheduledTaskTrigger -AtLogOn -User ([Security.Principal.WindowsIdentity]::GetCurrent().Name);"
        "$s=New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 24);"
        "Register-ScheduledTask -TaskName %s -Action $a -Trigger $t -Settings $s -Force | Out-Null;"
        % (q(exe), q(args), q(name)))


def resume_wanted(cfg):
    return bool(cfg.get("resume_on_logon", True) and cfg["dest"] and cfg["sources"])


def apply_schedule(cfg):
    script = "$ErrorActionPreference='Stop';" + ps_unregister(OLD_TASK)
    if resume_wanted(cfg):
        script += ps_register_logon(TASK_RESUME, "--resume")
    else:
        script += ps_unregister(TASK_RESUME)
    if cfg["copy_schedule"]:
        script += ps_register(TASK_COPY, "--copy", cfg["copy_days"], cfg["copy_time"])
    else:
        script += ps_unregister(TASK_COPY)
    if cfg["archive_enabled"] and cfg["archive_schedule"]:
        script += ps_register(TASK_ARCHIVE, "--archive", cfg["archive_days"], cfg["archive_time"])
    else:
        script += ps_unregister(TASK_ARCHIVE)
    ok, out = powershell(script)
    if ok:
        cfg["task_exe"] = self_command("")[0]  # задачи теперь запускают именно этот exe
    return ok, out


def schedule_needs_update(cfg):
    """Расписание включено, но задачи настроены на другой exe (например, на прошлую версию)."""
    active = cfg["copy_schedule"] or (cfg["archive_enabled"] and cfg["archive_schedule"]) or resume_wanted(cfg)
    return bool(active) and os.path.normcase(cfg.get("task_exe", "")) != os.path.normcase(self_command("")[0])


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_command():
    exe, args = self_command("--tray")
    return '"%s" %s' % (exe, args)


def get_autostart():
    if os.name != "nt":
        return ""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, APP_NAME)[0]
    except OSError:
        return ""


def set_autostart(on):
    """Запуск вместе с Windows: сразу в трей, без пароля."""
    if os.name != "nt":
        return True
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(k, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


def autostart_needs_update(cfg):
    return os.name == "nt" and bool(cfg.get("autostart")) and get_autostart() != autostart_command()


def schedule_text(on, days, hhmm):
    if not on:
        return "вручную"
    d = "каждый день" if len(days) == 7 else ", ".join(DAYS[i] for i in sorted(days))
    return "%s в %s" % (d, hhmm)


# ---------------------------------------------------------------- окно
def gui(tray_only=False):
    import ui  # окно в отдельном файле ui.py (customtkinter)
    ui.run_gui(sys.modules[__name__], tray_only=tray_only)


def main():
    if "--version" in sys.argv:
        print(__version__)
        return
    if any(a in sys.argv for a in ("--copy", "--archive", "--run", "--resume")):
        cfg = load_config()
        if cfg["_status"] != "ok":
            log = make_log(cfg, "copy" if ("--copy" in sys.argv or "--resume" in sys.argv) else "archive", None)
            log.write("НЕ ЗАПУЩЕНО: настройки %s. Откройте программу, введите пароль и нажмите «Сохранить»." % (
                "изменены вне программы" if cfg["_status"] == "tampered" else "не подтверждены на этом компьютере"))
            sys.exit(2)
    if "--resume" in sys.argv:
        sys.exit(0 if run_resume(cfg) else 1)
    if "--copy" in sys.argv:
        sys.exit(0 if run_copy(cfg) else 1)
    if "--archive" in sys.argv:
        sys.exit(0 if run_archive(cfg, manual=False) else 1)
    if "--run" in sys.argv:  # задача от версии 1.0.0: копирование, потом архив, если включён
        ok = run_copy(cfg)
        if cfg["archive_enabled"]:
            ok = run_archive(cfg, manual=False) and ok
        sys.exit(0 if ok else 1)
    gui(tray_only="--tray" in sys.argv)


if __name__ == "__main__":
    main()
