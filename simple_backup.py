# -*- coding: utf-8 -*-
"""
Простой Бэкап — программа резервного копирования для Windows.

При каждом запуске:
  1. Копирует отмеченные папки всех источников в <Бэкап в>\\full_ГГГГ-ММ-ДД\\<источник>\\<папка>
     (robocopy /MIR). Видео и исключённые папки пропускаются.
  2. Если копирование успешно и архив включён: упаковывает каждую папку в 7z
     в <Архив на>\\<год>\\full_ДАТА\\<источник>\\<папка>.7z и проверяет архив.
  3. Удаляет папки full_ДАТА в <Бэкап в> старше N дней. Последний удачный бэкап не удаляется никогда.

Запуск:
  SimpleBackup.exe          — окно
  SimpleBackup.exe --run    — бэкап без окна (так запускает Планировщик заданий)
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

APP_NAME = "SimpleBackup"
TASK_NAME = "SimpleBackup"
PREFIX = "full_"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # не показывать окна консоли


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
    "dest": "",
    "archive_enabled": False,
    "archive_dest": "",
    "sevenzip": "",              # пусто = найти автоматически
    "keep_days": 7,
    "schedule_enabled": False,
    "schedule_time": "02:00",
}


# ---------------------------------------------------------------- файлы настроек
def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        merged = dict(default)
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
    return load_json(config_file(), DEFAULT_CONFIG)


def load_state():
    return load_json(state_file(), {"last_ok": "", "last_run": "", "last_result": ""})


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


def check_config(cfg):
    """Список проблем, из-за которых бэкап нельзя запустить."""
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
    if cfg["archive_enabled"]:
        if not cfg["archive_dest"]:
            problems.append("Выберите, куда класть архивы («Архив на»), или снимите галочку архива.")
        if not find_7z(cfg):
            problems.append("Не найден 7-Zip. Установите его с 7-zip.org или укажите 7z.exe.")
    return problems


# ---------------------------------------------------------------- журнал
class Log:
    def __init__(self, log_dir, stamp, sink=None):
        self.sink, self.path, self.robocopy_log = sink, None, None
        try:
            os.makedirs(log_dir, exist_ok=True)
            self.path = os.path.join(log_dir, "backup_%s.log" % stamp)
            self.robocopy_log = os.path.join(log_dir, "robocopy_%s.log" % stamp)
        except OSError as e:
            self.write("ВНИМАНИЕ: не удалось создать папку журналов %s: %s" % (log_dir, e))

    def write(self, msg):
        line = "[%s] %s" % (dt.datetime.now().strftime("%H:%M:%S"), msg)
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


# ---------------------------------------------------------------- шаг 1: копирование
def step_copy(cfg, log, stop, dest):
    log.write("Шаг 1. Копирование в %s" % dest)
    exts = []
    if cfg["skip_video"]:
        exts = ["*." + e.strip(" .*") for e in cfg["video_ext"].replace(",", " ").split() if e.strip(" .*")]
    jobs = []
    errors = 0
    for s in cfg["sources"]:
        if not s["folders"]:
            continue
        if not os.path.isdir(s["path"]):
            log.write("ОШИБКА: источник недоступен: %s" % s["path"])
            errors += 1
            continue
        present = list_subfolders(s["path"])
        known = {k.lower() for k in s.get("known", [])} | {f.lower() for f in s["folders"]}
        for new in present:
            if new.lower() not in known:
                log.write("ВНИМАНИЕ: в %s найдена новая папка «%s». Она не копируется, пока вы её не отметите."
                          % (s["path"], new))
        for f in s["folders"]:
            jobs.append((s, f))

    for i, (s, folder) in enumerate(jobs, 1):
        if stop.is_set():
            raise Stopped
        src = os.path.join(s["path"], folder)
        if not os.path.isdir(src):
            log.write("ОШИБКА: папка не найдена: %s" % src)
            errors += 1
            continue
        log.write("Копирую «%s» (%d из %d)..." % (folder, i, len(jobs)))
        args = ["robocopy", src, os.path.join(dest, s["name"], folder),
                "/MIR", "/Z", "/DCOPY:T", "/R:2", "/W:5", "/NP", "/XJ"]
        if exts:
            args += ["/XF"] + exts
        xd = [norm(x) for x in cfg["exclude_dirs"] if same_or_inside(x, src) and not same_or_inside(src, x)]
        if any(same_or_inside(src, x) for x in cfg["exclude_dirs"]):
            log.write("  пропуск: папка целиком в исключениях")
            continue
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


# ---------------------------------------------------------------- шаг 2: архив
def step_archive(cfg, log, stop, backup_dir, backup_date):
    seven = find_7z(cfg)
    target = os.path.join(cfg["archive_dest"], backup_date[:4], PREFIX + backup_date)
    log.write("Шаг 2. Архивация в %s" % target)
    if not seven:
        log.write("ОШИБКА: не найден 7-Zip.")
        return False
    jobs = [(src, f) for src in list_subfolders(backup_dir) if src != "logs"
            for f in list_subfolders(os.path.join(backup_dir, src))]
    errors = 0
    for i, (src_name, folder) in enumerate(jobs, 1):
        if stop.is_set():
            raise Stopped
        out_dir = os.path.join(target, src_name)
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError as e:
            log.write("ОШИБКА: не удалось создать %s. Подключён ли диск? (%s)" % (out_dir, e))
            return False
        final = os.path.join(out_dir, folder + ".7z")
        tmp = final + ".tmp"
        if os.path.exists(tmp):
            os.remove(tmp)
        log.write("Архивирую «%s» (%d из %d)..." % (folder, i, len(jobs)))
        rc = run_cmd([seven, "a", "-t7z", "-y", tmp, os.path.join(backup_dir, src_name, folder, "*")], stop)
        if rc < 0:
            raise Stopped
        if rc not in (0, 1):  # 1 = предупреждение 7-Zip, архив создан
            log.write("  ОШИБКА 7-Zip, код %d" % rc)
            errors += 1
            continue
        rc_t = run_cmd([seven, "t", "-t7z", tmp], stop)
        if rc_t < 0:
            raise Stopped
        if rc_t != 0:
            log.write("  ОШИБКА проверки архива, код %d. Архив не сохранён." % rc_t)
            errors += 1
            try:
                os.remove(tmp)
            except OSError:
                pass
            continue
        os.replace(tmp, final)
        log.write("  OK, архив проверен" + (" (с предупреждениями 7-Zip)" if rc == 1 else ""))
    if errors:
        log.write("Архивация завершена с ошибками: %d" % errors)
        return False
    log.write("Архивация успешна.")
    return True


# ---------------------------------------------------------------- шаг 3: старые бэкапы
def step_cleanup(cfg, log, keep_name, today):
    days = int(cfg["keep_days"])
    log.write("Шаг 3. Удаление бэкапов старше %d дн. (последний удачный %s сохраняется)" % (days, keep_name))
    errors = 0
    for name in sorted(os.listdir(cfg["dest"])):
        path = os.path.join(cfg["dest"], name)
        if not (name.startswith(PREFIX) and os.path.isdir(path)) or name == keep_name:
            continue
        try:
            d = dt.datetime.strptime(name[len(PREFIX):], "%Y-%m-%d").date()
        except ValueError:
            continue
        if (today - d).days <= days:
            continue
        shutil.rmtree(path, ignore_errors=True)
        if os.path.exists(path):
            log.write("  ОШИБКА: не удалось удалить %s" % path)
            errors += 1
        else:
            log.write("  Удалено: %s" % name)
    return errors == 0


# ---------------------------------------------------------------- весь бэкап
def run_backup(cfg, sink=None, stop=None):
    """Возвращает True, если всё прошло без ошибок."""
    stop = stop or threading.Event()
    now = dt.datetime.now()
    today = now.strftime("%Y-%m-%d")
    log = Log(os.path.join(cfg["dest"], "logs") if cfg["dest"] else app_dir(), now.strftime("%Y-%m-%d_%H-%M"), sink)

    problems = check_config(cfg)
    if problems:
        for p in problems:
            log.write("НЕ ЗАПУЩЕНО: " + p)
        return False
    lock = acquire_lock()
    if lock is None:
        log.write("Бэкап уже выполняется. Второй запуск отменён.")
        return False

    state = load_state()
    ok = False
    try:
        state.update(last_run=now.strftime("%d.%m.%Y %H:%M"), last_result="ВЫПОЛНЯЕТСЯ")
        save_json(state_file(), state)
        backup_dir = os.path.join(cfg["dest"], PREFIX + today)
        os.makedirs(backup_dir, exist_ok=True)

        ok = step_copy(cfg, log, stop, backup_dir)
        if ok:
            state["last_ok"] = today
            save_json(state_file(), state)
            if cfg["archive_enabled"]:
                ok = step_archive(cfg, log, stop, backup_dir, today) and ok
            ok = step_cleanup(cfg, log, PREFIX + today, now.date()) and ok
        else:
            log.write("Копирование неудачно: архивация и удаление старых бэкапов пропущены.")
    except Stopped:
        log.write("Остановлено пользователем.")
        ok = False
    except Exception as e:  # непредвиденная ошибка должна попасть в журнал
        log.write("НЕПРЕДВИДЕННАЯ ОШИБКА: %r" % e)
        ok = False
    finally:
        state["last_result"] = "OK" if ok else "ОШИБКА"
        save_json(state_file(), state)
        release_lock(lock)
    log.write("ГОТОВО: всё успешно." if ok else "ГОТОВО С ОШИБКАМИ. Журнал: %s" % log.path)
    return ok


def acquire_lock():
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


def release_lock(f):
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        f.close()
    except OSError:
        pass


# ---------------------------------------------------------------- Планировщик заданий
def self_command():
    if getattr(sys, "frozen", False):
        return sys.executable, "--run"
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return (pyw if os.path.isfile(pyw) else sys.executable), '"%s" --run' % os.path.abspath(__file__)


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


def schedule_set(hhmm):
    exe, args = self_command()
    return powershell(
        "$ErrorActionPreference='Stop';"
        "$a=New-ScheduledTaskAction -Execute %s -Argument %s;"
        "$t=New-ScheduledTaskTrigger -Daily -At %s;"
        # StartWhenAvailable: компьютер был выключен в это время — запустить, когда включат
        "$s=New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew "
        "-ExecutionTimeLimit (New-TimeSpan -Hours 12);"
        "Register-ScheduledTask -TaskName %s -Action $a -Trigger $t -Settings $s -Force | Out-Null"
        % (q(exe), q(args), q(hhmm), q(TASK_NAME)))


def schedule_remove():
    return powershell("Unregister-ScheduledTask -TaskName %s -Confirm:$false -ErrorAction SilentlyContinue"
                      % q(TASK_NAME))


# ---------------------------------------------------------------- окно
def gui():
    import tkinter as tk
    from tkinter import ttk, messagebox, filedialog

    cfg = load_config()
    root = tk.Tk()
    root.title("Простой Бэкап")
    root.geometry("820x760")
    root.minsize(700, 640)
    P = {"padx": 4, "pady": 3}
    main = ttk.Frame(root, padding=8)
    main.pack(fill="both", expand=True)
    main.columnconfigure(0, weight=1)

    # ---------- ЧТО КОПИРОВАТЬ
    what = ttk.LabelFrame(main, text="Что копировать", padding=6)
    what.grid(row=0, column=0, sticky="nsew")
    what.columnconfigure(0, weight=1)
    what.columnconfigure(1, weight=2)
    what.rowconfigure(1, weight=1)
    main.rowconfigure(0, weight=2)

    ttk.Label(what, text="Источники:").grid(row=0, column=0, sticky="w")
    folders_lbl = ttk.Label(what, text="Папки:")
    folders_lbl.grid(row=0, column=1, sticky="w", padx=(10, 0))
    src_list = tk.Listbox(what, height=7, exportselection=False)
    src_list.grid(row=1, column=0, sticky="nsew")
    fold_tree = ttk.Treeview(what, show="tree", height=7, selectmode="none")
    fold_tree.grid(row=1, column=1, sticky="nsew", padx=(10, 0))
    sb = ttk.Scrollbar(what, orient="vertical", command=fold_tree.yview)
    sb.grid(row=1, column=2, sticky="ns")
    fold_tree.configure(yscrollcommand=sb.set)
    src_btns = ttk.Frame(what)
    src_btns.grid(row=2, column=0, sticky="w", pady=(4, 0))
    fold_btns = ttk.Frame(what)
    fold_btns.grid(row=2, column=1, sticky="w", padx=(10, 0), pady=(4, 0))

    def cur_source():
        sel = src_list.curselection()
        return cfg["sources"][sel[0]] if sel else None

    def fill_sources(select=None):
        src_list.delete(0, "end")
        for s in cfg["sources"]:
            src_list.insert("end", s["path"])
        if cfg["sources"]:
            i = select if select is not None else 0
            src_list.selection_set(i)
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
        for f in s["folders"]:  # отмеченные, но пропавшие из источника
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

    # ---------- НЕ КОПИРОВАТЬ
    skip = ttk.LabelFrame(main, text="Не копировать", padding=6)
    skip.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
    skip.columnconfigure(1, weight=1)
    video_var = tk.BooleanVar(value=cfg["skip_video"])
    ttk.Checkbutton(skip, text="Видео:", variable=video_var).grid(row=0, column=0, sticky="w")
    ext_var = tk.StringVar(value=cfg["video_ext"])
    ttk.Entry(skip, textvariable=ext_var).grid(row=0, column=1, columnspan=2, sticky="we", **P)
    ttk.Label(skip, text="Папки:").grid(row=1, column=0, sticky="nw")
    excl_list = tk.Listbox(skip, height=3)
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

    ttk.Button(eb, text="+ Исключить папку", command=add_excl).pack(fill="x")
    ttk.Button(eb, text="− Убрать", command=del_excl).pack(fill="x", pady=2)

    # ---------- КУДА
    where = ttk.LabelFrame(main, text="Куда и когда", padding=6)
    where.grid(row=2, column=0, sticky="we", pady=(6, 0))
    where.columnconfigure(1, weight=1)
    dest_var = tk.StringVar(value=cfg["dest"])
    arch_on = tk.BooleanVar(value=cfg["archive_enabled"])
    arch_var = tk.StringVar(value=cfg["archive_dest"])

    def browse(var, title):
        p = filedialog.askdirectory(title=title)
        if p:
            var.set(norm(p))

    ttk.Label(where, text="Бэкап в:").grid(row=0, column=0, sticky="w")
    ttk.Entry(where, textvariable=dest_var).grid(row=0, column=1, sticky="we", **P)
    ttk.Button(where, text="Обзор", command=lambda: browse(dest_var, "Куда копировать")).grid(row=0, column=2)
    days_box = ttk.Frame(where)
    days_box.grid(row=0, column=3, padx=(10, 0))
    ttk.Label(days_box, text="Хранить").pack(side="left")
    days_var = tk.StringVar(value=str(cfg["keep_days"]))
    ttk.Spinbox(days_box, from_=1, to=365, width=4, textvariable=days_var).pack(side="left", padx=3)
    ttk.Label(days_box, text="дн.").pack(side="left")

    ttk.Checkbutton(where, text="Архив 7z на:", variable=arch_on).grid(row=1, column=0, sticky="w")
    ttk.Entry(where, textvariable=arch_var).grid(row=1, column=1, sticky="we", **P)
    ttk.Button(where, text="Обзор", command=lambda: browse(arch_var, "Куда класть архивы")).grid(row=1, column=2)
    seven_lbl = ttk.Label(where, foreground="gray")
    seven_lbl.grid(row=1, column=3, sticky="w", padx=(10, 0))

    def refresh_7z():
        seven_lbl.configure(text="7-Zip найден" if find_7z(cfg) else "7-Zip не найден")
    refresh_7z()

    sched_on = tk.BooleanVar(value=cfg["schedule_enabled"])
    time_var = tk.StringVar(value=cfg["schedule_time"])
    sbox = ttk.Frame(where)
    sbox.grid(row=2, column=0, columnspan=4, sticky="w", pady=(2, 0))
    ttk.Checkbutton(sbox, text="Каждый день в", variable=sched_on).pack(side="left")
    ttk.Entry(sbox, textvariable=time_var, width=6).pack(side="left", padx=4)

    # ---------- статус, кнопки, журнал
    status_var = tk.StringVar()

    def refresh_status():
        st = load_state()
        if not st.get("last_run"):
            status_var.set("Бэкап ещё не запускался.")
            return
        status_var.set("Последний бэкап: %s — %s.   Последний удачный: %s" % (
            st["last_run"], st.get("last_result") or "-",
            dt.datetime.strptime(st["last_ok"], "%Y-%m-%d").strftime("%d.%m.%Y") if st.get("last_ok") else "нет"))
    refresh_status()
    ttk.Label(main, textvariable=status_var, font=("Segoe UI", 10, "bold")).grid(row=3, column=0, sticky="w", pady=(8, 2))

    btns = ttk.Frame(main)
    btns.grid(row=4, column=0, sticky="we")
    log_txt = tk.Text(main, height=9, state="disabled", wrap="word")
    log_txt.grid(row=5, column=0, sticky="nsew", pady=(4, 0))
    main.rowconfigure(5, weight=1)

    msgs = queue.Queue()
    stop = threading.Event()
    worker = {"t": None}

    def collect():
        cfg["skip_video"] = video_var.get()
        cfg["video_ext"] = ext_var.get().strip()
        cfg["dest"] = norm(dest_var.get())
        cfg["archive_enabled"] = arch_on.get()
        cfg["archive_dest"] = norm(arch_var.get())
        cfg["schedule_enabled"] = sched_on.get()
        try:
            cfg["keep_days"] = max(1, int(days_var.get()))
        except ValueError:
            raise ValueError("Число дней хранения должно быть целым числом.")
        try:
            cfg["schedule_time"] = dt.datetime.strptime(time_var.get().strip(), "%H:%M").strftime("%H:%M")
        except ValueError:
            raise ValueError("Время укажите как ЧЧ:ММ, например 02:00.")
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
        if cfg["schedule_enabled"]:
            ok, out = schedule_set(cfg["schedule_time"])
            msg = ("Бэкап будет запускаться каждый день в %s." % cfg["schedule_time"]) if ok else \
                ("Не удалось создать задачу в Планировщике:\n" + out)
        else:
            ok, out = schedule_remove()
            ok, msg = True, "Автозапуск выключен."
        problems = check_config(cfg)
        if problems:
            msg += "\n\nДо запуска нужно исправить:\n• " + "\n• ".join(problems)
        (messagebox.showinfo if ok else messagebox.showerror)("Сохранено", "Настройки сохранены.\n" + msg)

    def run_now():
        if worker["t"] and worker["t"].is_alive():
            return
        try:
            collect()
        except ValueError as e:
            messagebox.showerror("Ошибка", str(e))
            return
        problems = check_config(cfg)
        if problems:
            messagebox.showwarning("Нельзя запустить", "• " + "\n• ".join(problems))
            return
        stop.clear()
        log_txt.configure(state="normal")
        log_txt.delete("1.0", "end")
        log_txt.configure(state="disabled")
        run_btn.configure(state="disabled")
        stop_btn.configure(state="normal")
        snapshot = json.loads(json.dumps(cfg))
        worker["t"] = threading.Thread(
            target=lambda: msgs.put(("done", run_backup(snapshot, lambda s: msgs.put(("log", s)), stop))),
            daemon=True)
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
                    run_btn.configure(state="normal")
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
    run_btn = ttk.Button(btns, text="▶ Запустить сейчас", command=run_now)
    run_btn.pack(side="left", padx=6)
    stop_btn = ttk.Button(btns, text="■ Стоп", command=stop.set, state="disabled")
    stop_btn.pack(side="left")
    ttk.Button(btns, text="Открыть журналы", command=open_logs).pack(side="right")

    def on_close():
        if worker["t"] and worker["t"].is_alive():
            if not messagebox.askyesno("Бэкап идёт", "Бэкап ещё выполняется. Остановить и выйти?"):
                return
            stop.set()
            worker["t"].join(timeout=15)
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    fill_sources()
    fill_excl()
    poll()
    root.mainloop()


def main():
    if "--run" in sys.argv:
        sys.exit(0 if run_backup(load_config()) else 1)
    gui()


if __name__ == "__main__":
    main()
