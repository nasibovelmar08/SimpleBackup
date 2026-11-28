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
  SimpleBackup.exe              — окно
  SimpleBackup.exe --copy       — копирование без окна (Планировщик заданий)
  SimpleBackup.exe --archive    — архивация без окна (Планировщик заданий)
  SimpleBackup.exe --version    — показать версию
"""
import base64
import datetime as dt
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time

__version__ = "1.0.1"  # при каждой новой сборке: 1.0.2, 1.0.3, ...

APP_NAME = "SimpleBackup"
TASK_COPY = "SimpleBackup-Copy"
TASK_ARCHIVE = "SimpleBackup-Archive"
OLD_TASK = "SimpleBackup"  # задача версии 1.0.0, удаляется при сохранении
PREFIX = "full_"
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


DEFAULT_CONFIG = {
    # [{"path": "G:\\My Drive", "name": "My Drive", "folders": [отмеченные], "known": [все, что видел пользователь]}]
    "sources": [],
    "exclude_dirs": [],          # полные пути папок, которые не копировать
    "skip_video": True,
    "video_ext": "mp4 avi mkv mov wmv flv mpeg mpg webm m4v 3gp",
    # 3. Куда копировать и когда
    "dest": "",
    "keep_days": 7,
    "copy_schedule": False,
    "copy_days": [0, 1, 2, 3, 4, 5, 6],   # 0 = понедельник
    "copy_time": "02:00",
    # 4. Что архивировать
    "archive_enabled": False,
    "archive_mode": "latest",    # latest | weekday | date
    "archive_weekday": 4,        # для weekday: 4 = пятница
    "archive_date": "",          # для date: ГГГГ-ММ-ДД
    "archive_schedule": False,
    "archive_days": [5],
    "archive_time": "05:00",
    # 5. Куда отправить архив
    "archive_dest": "",
    "sevenzip": "",              # пусто = найти автоматически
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
    cfg = load_json(config_file(), DEFAULT_CONFIG)
    if "schedule_enabled" in cfg:  # настройки версии 1.0.0
        cfg["copy_schedule"] = cfg.pop("schedule_enabled")
        cfg["copy_time"] = cfg.pop("schedule_time", cfg["copy_time"])
    return cfg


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


def copies_on_disk(cfg):
    """Даты копий full_ГГГГ-ММ-ДД, которые есть в папке бэкапа."""
    result = []
    for name in list_subfolders(cfg["dest"]) if cfg["dest"] else []:
        if name.startswith(PREFIX):
            try:
                dt.datetime.strptime(name[len(PREFIX):], "%Y-%m-%d")
                result.append(name[len(PREFIX):])
            except ValueError:
                pass
    return sorted(result)


def good_copies(cfg, state):
    """Копии, которые есть на диске и завершились без ошибок."""
    return [d for d in copies_on_disk(cfg) if state["copies"].get(d, {}).get("status") == "OK"]


def choose_copy(cfg, state):
    """Какую копию архивировать. Возвращает (дата или None, пояснение)."""
    ok = good_copies(cfg, state)
    mode = cfg["archive_mode"]
    if mode == "weekday":
        wd = int(cfg["archive_weekday"])
        cand = [d for d in ok if dt.datetime.strptime(d, "%Y-%m-%d").weekday() == wd]
        if not cand:
            return None, "нет удачной копии за %s" % DAYS_FULL[wd]
        return cand[-1], "последняя удачная копия за %s" % DAYS_FULL[wd]
    if mode == "date":
        d = cfg["archive_date"]
        if not d:
            return None, "не выбрана дата копии"
        if d not in ok:
            return None, "копии за %s нет или она завершилась с ошибкой" % fmt_date(d)
        return d, "выбранная копия"
    if not ok:
        return None, "нет ни одной удачной копии"
    return ok[-1], "последняя удачная копия"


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
    def __init__(self, log_dir, kind, sink=None):
        self.sink, self.path, self.robocopy_log = sink, None, None
        stamp = dt.datetime.now().strftime("%Y-%m-%d_%H-%M")
        try:
            os.makedirs(log_dir, exist_ok=True)
            self.path = os.path.join(log_dir, "%s_%s.log" % (kind, stamp))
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


def make_log(cfg, kind, sink):
    return Log(os.path.join(cfg["dest"], "logs") if cfg["dest"] else os.path.join(app_dir(), "logs"), kind, sink)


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
def try_lock():
    os.makedirs(app_dir(), exist_ok=True)
    try:
        f = open(os.path.join(app_dir(), "running.lock"), "w")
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
def copy_folders(cfg, log, stop, dest):
    log.write("Копирование в %s" % dest)
    exts = []
    if cfg["skip_video"]:
        exts = ["*." + e.strip(" .*") for e in cfg["video_ext"].replace(",", " ").split() if e.strip(" .*")]
    jobs, errors = [], 0
    for s in cfg["sources"]:
        if not s["folders"]:
            continue
        if not os.path.isdir(s["path"]):
            log.write("ОШИБКА: источник недоступен: %s" % s["path"])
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
            errors += 1
            continue
        if any(same_or_inside(src, x) for x in cfg["exclude_dirs"]):
            log.write("Пропуск «%s»: папка целиком в исключениях" % folder)
            continue
        log.write("Копирую «%s» (%d из %d)..." % (folder, i, len(jobs)))
        args = ["robocopy", src, os.path.join(dest, s["name"], folder),
                "/MIR", "/Z", "/DCOPY:T", "/R:2", "/W:5", "/NP", "/XJ"]
        if exts:
            args += ["/XF"] + exts
        xd = [norm(x) for x in cfg["exclude_dirs"] if same_or_inside(x, src)]
        if xd:
            args += ["/XD"] + xd
        if log.robocopy_log:
            args.append("/UNILOG+:" + log.robocopy_log)
        rc = run_cmd(args, stop)
        if rc < 0:
            raise Stopped
        if rc >= 8:
            log.write("  ОШИБКА robocopy, код %d. Подробности: %s" % (rc, log.robocopy_log))
            errors += 1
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
    for d in copies_on_disk(cfg):
        if d in keep or (today - dt.datetime.strptime(d, "%Y-%m-%d").date()).days <= days:
            continue
        path = os.path.join(cfg["dest"], PREFIX + d)
        shutil.rmtree(path, ignore_errors=True)
        if os.path.exists(path):
            log.write("  ОШИБКА: не удалось удалить %s" % path)
            errors += 1
        else:
            log.write("  Удалена копия %s" % fmt_date(d))
            update_state(lambda st: st["copies"].pop(d, None))
    return errors == 0


def run_copy(cfg, sink=None, stop=None):
    """Копирование + удаление старых копий. True, если всё без ошибок."""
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
        today = now.strftime("%Y-%m-%d")
        update_state(lambda st: st["copies"].update({today: {"status": "ВЫПОЛНЯЕТСЯ", "archived": ""}}))
        backup_dir = os.path.join(cfg["dest"], PREFIX + today)
        os.makedirs(backup_dir, exist_ok=True)
        ok = copy_folders(cfg, log, stop, backup_dir)
        update_state(lambda st: st["copies"].__setitem__(today, {"status": "OK" if ok else "ОШИБКА", "archived": ""}))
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
        release_lock(lock)
    log.write("ГОТОВО: копирование успешно." if ok else "ГОТОВО С ОШИБКАМИ. Журнал: %s" % log.path)
    return ok


# ---------------------------------------------------------------- архивация
def archive_copy(cfg, log, stop, date):
    seven = find_7z(cfg)
    src_dir = os.path.join(cfg["dest"], PREFIX + date)
    target = os.path.join(cfg["archive_dest"], date[:4], PREFIX + date)
    log.write("Архивирую копию %s в %s" % (fmt_date(date), target))
    try:
        os.makedirs(target, exist_ok=True)
    except OSError as e:
        log.write("ОШИБКА: не удалось создать %s. Подключён ли диск? (%s)" % (target, e))
        return False
    done = os.path.join(target, DONE_FILE)
    if os.path.exists(done):
        os.remove(done)  # архив переделывается: пока не готов, отметки нет
    jobs = [(s, f) for s in list_subfolders(src_dir) if s != "logs"
            for f in list_subfolders(os.path.join(src_dir, s))]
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
    with open(done, "w", encoding="utf-8-sig") as f:
        f.write("Архив копии %s полностью готов и проверен.\nСоздан: %s\nПростой Бэкап %s\n\n%s\n" % (
            fmt_date(date), dt.datetime.now().strftime("%d.%m.%Y %H:%M"), __version__, "\n".join(made)))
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
        release_lock(lock)
    log.write("ГОТОВО: архивация успешна." if ok else "ГОТОВО С ОШИБКАМИ. Журнал: %s" % log.path)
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


def apply_schedule(cfg):
    script = "$ErrorActionPreference='Stop';" + ps_unregister(OLD_TASK)
    if cfg["copy_schedule"]:
        script += ps_register(TASK_COPY, "--copy", cfg["copy_days"], cfg["copy_time"])
    else:
        script += ps_unregister(TASK_COPY)
    if cfg["archive_enabled"] and cfg["archive_schedule"]:
        script += ps_register(TASK_ARCHIVE, "--archive", cfg["archive_days"], cfg["archive_time"])
    else:
        script += ps_unregister(TASK_ARCHIVE)
    return powershell(script)


def schedule_text(on, days, hhmm):
    if not on:
        return "вручную"
    d = "каждый день" if len(days) == 7 else ", ".join(DAYS[i] for i in sorted(days))
    return "%s в %s" % (d, hhmm)


# ---------------------------------------------------------------- окно
def gui():
    import tkinter as tk
    from tkinter import ttk, messagebox, filedialog

    cfg = load_config()
    root = tk.Tk()
    root.title("Простой Бэкап %s" % __version__)
    root.geometry("860x900")
    root.minsize(760, 700)
    P = {"padx": 4, "pady": 2}
    main = ttk.Frame(root, padding=8)
    main.pack(fill="both", expand=True)
    main.columnconfigure(0, weight=1)

    def section(row, title):
        f = ttk.LabelFrame(main, text=title, padding=(6, 3))
        f.grid(row=row, column=0, sticky="nsew", pady=(0, 5))
        return f

    def browse(var, title):
        p = filedialog.askdirectory(title=title)
        if p:
            var.set(norm(p))

    def day_boxes(parent, chosen):
        vars_ = []
        for i, name in enumerate(DAYS):
            v = tk.BooleanVar(value=i in chosen)
            ttk.Checkbutton(parent, text=name, variable=v).pack(side="left")
            vars_.append(v)
        return vars_

    # ---------- 1. ЧТО КОПИРОВАТЬ
    what = section(0, "1. Что копировать")
    main.rowconfigure(0, weight=1)
    what.columnconfigure(0, weight=1)
    what.columnconfigure(1, weight=2)
    what.rowconfigure(1, weight=1)
    ttk.Label(what, text="Источники:").grid(row=0, column=0, sticky="w")
    folders_lbl = ttk.Label(what, text="Папки:")
    folders_lbl.grid(row=0, column=1, sticky="w", padx=(10, 0))
    src_list = tk.Listbox(what, height=5, exportselection=False)
    src_list.grid(row=1, column=0, sticky="nsew")
    fold_tree = ttk.Treeview(what, show="tree", height=5, selectmode="none")
    fold_tree.grid(row=1, column=1, sticky="nsew", padx=(10, 0))
    sb = ttk.Scrollbar(what, orient="vertical", command=fold_tree.yview)
    sb.grid(row=1, column=2, sticky="ns")
    fold_tree.configure(yscrollcommand=sb.set)
    src_btns = ttk.Frame(what)
    src_btns.grid(row=2, column=0, sticky="w", pady=(3, 0))
    fold_btns = ttk.Frame(what)
    fold_btns.grid(row=2, column=1, sticky="w", padx=(10, 0), pady=(3, 0))

    def cur_source():
        sel = src_list.curselection()
        return cfg["sources"][sel[0]] if sel else None

    def fill_sources(select=None):
        src_list.delete(0, "end")
        for s in cfg["sources"]:
            src_list.insert("end", s["path"])
        if cfg["sources"]:
            src_list.selection_set(select if select is not None else 0)
        fill_folders()

    def fill_folders(*_):
        fold_tree.delete(*fold_tree.get_children())
        s = cur_source()
        if not s:
            folders_lbl.configure(text="Папки:")
            return
        folders_lbl.configure(text="Папки в «%s»:" % s["name"])
        present = list_subfolders(s["path"])
        if not os.path.isdir(s["path"]):
            fold_tree.insert("", "end", text="⚠ Источник сейчас недоступен")
        chosen = {f.lower() for f in s["folders"]}
        known = {k.lower() for k in s.get("known", [])}
        for f in present:
            mark = "☑" if f.lower() in chosen else "☐"
            new = "" if f.lower() in known else "   (новая)"
            fold_tree.insert("", "end", iid="f:" + f, text="%s %s%s" % (mark, f, new))
        for f in s["folders"]:
            if f not in present:
                fold_tree.insert("", "end", iid="f:" + f, text="☑ %s   (не найдена!)" % f)
        s["known"] = sorted(set(s.get("known", [])) | set(present), key=str.lower)

    def toggle(event):
        iid = fold_tree.identify_row(event.y)
        s = cur_source()
        if not s or not iid.startswith("f:"):
            return
        f = iid[2:]
        if any(x.lower() == f.lower() for x in s["folders"]):
            s["folders"] = [x for x in s["folders"] if x.lower() != f.lower()]
        else:
            s["folders"].append(f)
        fill_folders()

    def add_source():
        p = filedialog.askdirectory(title="Выберите папку-источник")
        if not p:
            return
        p = norm(p)
        if any(same_or_inside(p, s["path"]) or same_or_inside(s["path"], p) for s in cfg["sources"]):
            messagebox.showwarning("Источник", "Эта папка уже входит в другой источник (или наоборот).")
            return
        present = list_subfolders(p)
        cfg["sources"].append({"path": p, "name": source_name(p, [s["name"] for s in cfg["sources"]]),
                               "folders": list(present), "known": list(present)})
        fill_sources(len(cfg["sources"]) - 1)

    def remove_source():
        sel = src_list.curselection()
        if sel and messagebox.askyesno("Источник", "Убрать источник %s из списка?\n(Файлы не удаляются.)"
                                       % cfg["sources"][sel[0]]["path"]):
            del cfg["sources"][sel[0]]
            fill_sources()

    def set_all(on):
        s = cur_source()
        if s:
            s["folders"] = list_subfolders(s["path"]) if on else []
            fill_folders()

    ttk.Button(src_btns, text="+ Добавить", command=add_source).pack(side="left")
    ttk.Button(src_btns, text="− Убрать", command=remove_source).pack(side="left", padx=4)
    ttk.Button(fold_btns, text="Отметить все", command=lambda: set_all(True)).pack(side="left")
    ttk.Button(fold_btns, text="Снять все", command=lambda: set_all(False)).pack(side="left", padx=4)
    ttk.Button(fold_btns, text="Обновить", command=fill_folders).pack(side="left")
    ttk.Label(fold_btns, text="щёлкните по папке, чтобы отметить", foreground="gray").pack(side="left", padx=8)
    src_list.bind("<<ListboxSelect>>", fill_folders)
    fold_tree.bind("<Button-1>", toggle)

    # ---------- 2. ЧТО ИСКЛЮЧИТЬ
    skip = section(1, "2. Что исключить")
    skip.columnconfigure(1, weight=1)
    video_var = tk.BooleanVar(value=cfg["skip_video"])
    ttk.Checkbutton(skip, text="Видео:", variable=video_var).grid(row=0, column=0, sticky="w")
    ext_var = tk.StringVar(value=cfg["video_ext"])
    ttk.Entry(skip, textvariable=ext_var).grid(row=0, column=1, columnspan=2, sticky="we", **P)
    ttk.Label(skip, text="Папки:").grid(row=1, column=0, sticky="nw")
    excl_list = tk.Listbox(skip, height=2)
    excl_list.grid(row=1, column=1, sticky="we", **P)
    eb = ttk.Frame(skip)
    eb.grid(row=1, column=2, sticky="n")

    def fill_excl():
        excl_list.delete(0, "end")
        for x in cfg["exclude_dirs"]:
            excl_list.insert("end", x)

    def add_excl():
        s = cur_source()
        p = filedialog.askdirectory(title="Какую папку не копировать?", initialdir=s["path"] if s else None)
        if not p:
            return
        p = norm(p)
        if not any(same_or_inside(p, s2["path"]) for s2 in cfg["sources"]):
            messagebox.showwarning("Исключение", "Эта папка не находится внутри ни одного источника.")
            return
        if p not in cfg["exclude_dirs"]:
            cfg["exclude_dirs"].append(p)
        fill_excl()

    def del_excl():
        for i in reversed(excl_list.curselection()):
            del cfg["exclude_dirs"][i]
        fill_excl()

    ttk.Button(eb, text="+ Исключить папку", command=add_excl).pack(side="left")
    ttk.Button(eb, text="− Убрать", command=del_excl).pack(side="left", padx=4)

    # ---------- 3. КУДА КОПИРОВАТЬ И КОГДА
    where = section(2, "3. Куда копировать и когда")
    where.columnconfigure(1, weight=1)
    dest_var = tk.StringVar(value=cfg["dest"])
    ttk.Label(where, text="Бэкап в:").grid(row=0, column=0, sticky="w")
    ttk.Entry(where, textvariable=dest_var).grid(row=0, column=1, sticky="we", **P)
    ttk.Button(where, text="Обзор", command=lambda: browse(dest_var, "Куда копировать")).grid(row=0, column=2)
    keep = ttk.Frame(where)
    keep.grid(row=0, column=3, padx=(10, 0))
    ttk.Label(keep, text="Хранить").pack(side="left")
    days_var = tk.StringVar(value=str(cfg["keep_days"]))
    ttk.Spinbox(keep, from_=1, to=365, width=4, textvariable=days_var).pack(side="left", padx=3)
    ttk.Label(keep, text="дн.").pack(side="left")
    crow = ttk.Frame(where)
    crow.grid(row=1, column=0, columnspan=4, sticky="w", pady=(2, 0))
    copy_sched = tk.BooleanVar(value=cfg["copy_schedule"])
    ttk.Checkbutton(crow, text="По расписанию:", variable=copy_sched).pack(side="left")
    copy_days = day_boxes(crow, cfg["copy_days"])
    ttk.Label(crow, text="  в").pack(side="left")
    copy_time = tk.StringVar(value=cfg["copy_time"])
    ttk.Entry(crow, textvariable=copy_time, width=6).pack(side="left", padx=4)

    # ---------- 4. ЧТО АРХИВИРОВАТЬ
    arch = section(3, "4. Что архивировать")
    arch_on = tk.BooleanVar(value=cfg["archive_enabled"])
    ttk.Checkbutton(arch, text="Архивировать копии в 7z", variable=arch_on).grid(row=0, column=0, columnspan=3, sticky="w")
    mode_var = tk.StringVar(value=cfg["archive_mode"])
    ttk.Radiobutton(arch, text="Последнюю удачную копию", value="latest", variable=mode_var).grid(
        row=1, column=0, sticky="w", padx=(18, 0))
    ttk.Radiobutton(arch, text="Копию за день недели:", value="weekday", variable=mode_var).grid(
        row=2, column=0, sticky="w", padx=(18, 0))
    wd_var = tk.StringVar(value=DAYS_FULL[int(cfg["archive_weekday"])])
    ttk.Combobox(arch, textvariable=wd_var, values=DAYS_FULL, state="readonly", width=14).grid(
        row=2, column=1, sticky="w", **P)
    ttk.Label(arch, text="(самая свежая удачная копия за этот день)", foreground="gray").grid(row=2, column=2, sticky="w")
    ttk.Radiobutton(arch, text="Конкретную копию:", value="date", variable=mode_var).grid(
        row=3, column=0, sticky="w", padx=(18, 0))
    date_var = tk.StringVar()
    date_box = ttk.Combobox(arch, textvariable=date_var, state="readonly", width=34)
    date_box.grid(row=3, column=1, columnspan=2, sticky="w", **P)
    date_map = {}

    def fill_dates():
        tmp_cfg = dict(cfg, dest=norm(dest_var.get()))
        st = load_state()
        date_map.clear()
        values = []
        for d in reversed(copies_on_disk(tmp_cfg)):
            info = st["copies"].get(d, {})
            mark = "✓ готова" if info.get("status") == "OK" else "✗ неполная"
            if info.get("archived"):
                mark += ", в архиве"
            label = "%s  %s" % (fmt_date(d), mark)
            date_map[label] = d
            values.append(label)
        date_box.configure(values=values)
        cur = [lbl for lbl, d in date_map.items() if d == cfg["archive_date"]]
        date_var.set(cur[0] if cur else (fmt_date(cfg["archive_date"]) + "  (нет на диске)" if cfg["archive_date"] else ""))
    ttk.Button(arch, text="Обновить список", command=fill_dates).grid(row=3, column=3, sticky="w")
    arow = ttk.Frame(arch)
    arow.grid(row=4, column=0, columnspan=4, sticky="w", pady=(3, 0))
    arch_sched = tk.BooleanVar(value=cfg["archive_schedule"])
    ttk.Checkbutton(arow, text="По расписанию:", variable=arch_sched).pack(side="left")
    arch_days = day_boxes(arow, cfg["archive_days"])
    ttk.Label(arow, text="  в").pack(side="left")
    arch_time = tk.StringVar(value=cfg["archive_time"])
    ttk.Entry(arow, textvariable=arch_time, width=6).pack(side="left", padx=4)
    ttk.Label(arch, text="Если в это время идёт копирование, архивация дождётся его конца. "
                         "Неполные копии не архивируются.", foreground="gray").grid(
        row=5, column=0, columnspan=4, sticky="w")

    # ---------- 5. КУДА ОТПРАВИТЬ АРХИВ
    send = section(4, "5. Куда отправить архив")
    send.columnconfigure(1, weight=1)
    arch_dest = tk.StringVar(value=cfg["archive_dest"])
    ttk.Label(send, text="Архив на:").grid(row=0, column=0, sticky="w")
    ttk.Entry(send, textvariable=arch_dest).grid(row=0, column=1, sticky="we", **P)
    ttk.Button(send, text="Обзор", command=lambda: browse(arch_dest, "Куда отправлять архив")).grid(row=0, column=2)
    seven_lbl = ttk.Label(send, foreground="gray")
    seven_lbl.grid(row=0, column=3, sticky="w", padx=(10, 0))
    ttk.Label(send, text="Архив сначала собирается во временный файл и проверяется; под настоящим именем "
                         "появляется только проверенный. Когда всё готово, рядом создаётся _ГОТОВО.txt.",
              foreground="gray", wraplength=780).grid(row=1, column=0, columnspan=4, sticky="w")

    def refresh_7z():
        seven_lbl.configure(text="7-Zip найден" if find_7z(cfg) else "7-Zip не найден")

    # ---------- статус, кнопки, журнал
    status_var = tk.StringVar()

    def refresh_status():
        st = load_state()
        status_var.set("Последнее копирование: %s.   Последняя архивация: %s." % (
            st.get("last_copy") or "ещё не было", st.get("last_archive") or "ещё не было"))
        fill_dates()
    ttk.Label(main, textvariable=status_var, font=("Segoe UI", 10, "bold")).grid(row=5, column=0, sticky="w", pady=(2, 2))
    btns = ttk.Frame(main)
    btns.grid(row=6, column=0, sticky="we")
    log_txt = tk.Text(main, height=7, state="disabled", wrap="word")
    log_txt.grid(row=7, column=0, sticky="nsew", pady=(4, 0))
    main.rowconfigure(7, weight=1)

    msgs = queue.Queue()
    stop = threading.Event()
    worker = {"t": None}

    def parse_time(var, what_):
        try:
            return dt.datetime.strptime(var.get().strip(), "%H:%M").strftime("%H:%M")
        except ValueError:
            raise ValueError("Время %s укажите как ЧЧ:ММ, например 02:00." % what_)

    def collect():
        cfg["skip_video"] = video_var.get()
        cfg["video_ext"] = ext_var.get().strip()
        cfg["dest"] = norm(dest_var.get())
        try:
            cfg["keep_days"] = max(1, int(days_var.get()))
        except ValueError:
            raise ValueError("Число дней хранения должно быть целым числом.")
        cfg["copy_schedule"] = copy_sched.get()
        cfg["copy_days"] = [i for i, v in enumerate(copy_days) if v.get()]
        cfg["copy_time"] = parse_time(copy_time, "копирования")
        cfg["archive_enabled"] = arch_on.get()
        cfg["archive_mode"] = mode_var.get()
        cfg["archive_weekday"] = DAYS_FULL.index(wd_var.get())
        if date_var.get() in date_map:
            cfg["archive_date"] = date_map[date_var.get()]
        cfg["archive_schedule"] = arch_sched.get()
        cfg["archive_days"] = [i for i, v in enumerate(arch_days) if v.get()]
        cfg["archive_time"] = parse_time(arch_time, "архивации")
        cfg["archive_dest"] = norm(arch_dest.get())
        if cfg["archive_enabled"] and not find_7z(cfg):
            if messagebox.askyesno("7-Zip", "7-Zip не найден. Указать путь к 7z.exe?"):
                p = filedialog.askopenfilename(title="Где 7z.exe?", filetypes=[("7z.exe", "7z.exe")])
                if p:
                    cfg["sevenzip"] = norm(p)
            refresh_7z()
        save_json(config_file(), cfg)

    def save():
        try:
            collect()
        except ValueError as e:
            messagebox.showerror("Ошибка", str(e))
            return
        problems = check_copy_config(cfg) + (check_archive_config(cfg) if cfg["archive_enabled"] else [])
        ok, out = apply_schedule(cfg)
        msg = "Копирование: %s.\nАрхивация: %s." % (
            schedule_text(cfg["copy_schedule"], cfg["copy_days"], cfg["copy_time"]),
            schedule_text(cfg["archive_schedule"], cfg["archive_days"], cfg["archive_time"])
            if cfg["archive_enabled"] else "выключена")
        if not ok:
            msg += "\n\nНе удалось настроить Планировщик заданий:\n" + out
        if problems:
            msg += "\n\nНужно исправить:\n• " + "\n• ".join(problems)
        (messagebox.showinfo if ok else messagebox.showerror)("Сохранено", "Настройки сохранены.\n\n" + msg)

    def start(job, checker):
        if worker["t"] and worker["t"].is_alive():
            return
        try:
            collect()
        except ValueError as e:
            messagebox.showerror("Ошибка", str(e))
            return
        problems = checker(cfg)
        if problems:
            messagebox.showwarning("Нельзя запустить", "• " + "\n• ".join(problems))
            return
        stop.clear()
        log_txt.configure(state="normal")
        log_txt.delete("1.0", "end")
        log_txt.configure(state="disabled")
        for b in (copy_btn, arch_btn):
            b.configure(state="disabled")
        stop_btn.configure(state="normal")
        snapshot = json.loads(json.dumps(cfg))
        worker["t"] = threading.Thread(
            target=lambda: msgs.put(("done", job(snapshot, lambda s: msgs.put(("log", s)), stop))), daemon=True)
        worker["t"].start()

    def poll():
        try:
            while True:
                kind, val = msgs.get_nowait()
                if kind == "log":
                    log_txt.configure(state="normal")
                    log_txt.insert("end", val + "\n")
                    log_txt.see("end")
                    log_txt.configure(state="disabled")
                else:
                    for b in (copy_btn, arch_btn):
                        b.configure(state="normal")
                    stop_btn.configure(state="disabled")
                    refresh_status()
        except queue.Empty:
            pass
        root.after(200, poll)

    def open_logs():
        p = os.path.join(norm(dest_var.get()), "logs") if dest_var.get().strip() else ""
        if p and os.path.isdir(p) and os.name == "nt":
            os.startfile(p)
        else:
            messagebox.showinfo("Журналы", "Журналов пока нет. Они появятся в папке logs внутри «Бэкап в».")

    ttk.Button(btns, text="Сохранить", command=save).pack(side="left")
    copy_btn = ttk.Button(btns, text="▶ Копировать сейчас", command=lambda: start(run_copy, check_copy_config))
    copy_btn.pack(side="left", padx=(6, 0))
    arch_btn = ttk.Button(btns, text="▶ Архивировать сейчас",
                          command=lambda: start(run_archive, check_archive_config))
    arch_btn.pack(side="left", padx=6)
    stop_btn = ttk.Button(btns, text="■ Стоп", command=stop.set, state="disabled")
    stop_btn.pack(side="left")
    ttk.Button(btns, text="Открыть журналы", command=open_logs).pack(side="right")

    def on_close():
        if worker["t"] and worker["t"].is_alive():
            if not messagebox.askyesno("Идёт работа", "Копирование или архивация ещё идёт. Остановить и выйти?"):
                return
            stop.set()
            worker["t"].join(timeout=15)
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    fill_sources()
    fill_excl()
    refresh_7z()
    refresh_status()
    poll()
    root.mainloop()


def main():
    if "--version" in sys.argv:
        print(__version__)
        return
    if "--copy" in sys.argv:
        sys.exit(0 if run_copy(load_config()) else 1)
    if "--archive" in sys.argv:
        sys.exit(0 if run_archive(load_config(), manual=False) else 1)
    if "--run" in sys.argv:  # задача от версии 1.0.0: копирование, потом архив, если включён
        cfg = load_config()
        ok = run_copy(cfg)
        if cfg["archive_enabled"]:
            ok = run_archive(cfg, manual=False) and ok
        sys.exit(0 if ok else 1)
    gui()


if __name__ == "__main__":
    main()
