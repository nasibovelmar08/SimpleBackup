# -*- coding: utf-8 -*-
"""Окно программы «Простой Бэкап» (customtkinter): тёмно-зелёная тема, скруглённые элементы."""
import datetime as dt
import json
import os
import queue
import threading
from tkinter import filedialog, messagebox

import customtkinter as ctk

import art

THEMES = {
    "dark": dict(
        bg="#0B2318", header="#0F2E20", card="#12372A", field="#1A4634", border="#24583F",
        text="#FFFFFF", muted="#A9C8B6", title="#FFFFFF", accent="#22C55E", accent_hover="#16A34A",
        accent_text="#052E16", btn="#1E5039", btn_hover="#276448", chip_off="#1A4634", danger="#F87171",
        log_bg="#08190F", log_text="#D1FAE5", icon=(255, 255, 255), mode="dark",
        primary="#22C55E", primary_hover="#16A34A", primary_text="#052E16", switch_off="#1A4634",
    ),
    "light": dict(
        bg="#EEF4F0", header="#14532D", card="#FFFFFF", field="#F5F9F6", border="#CFE0D5",
        text="#123524", muted="#5B7A68", title="#14532D", accent="#166534", accent_hover="#14532D",
        accent_text="#FFFFFF", btn="#E3EFE7", btn_hover="#D2E6DA", chip_off="#E3EFE7", danger="#B91C1C",
        log_bg="#0F2E20", log_text="#D1FAE5", icon=(20, 83, 45), mode="light",
        primary="#4ADE80", primary_hover="#22C55E", primary_text="#052E16", switch_off="#B7CFC0",
    ),
}
FONT = "Segoe UI" if os.name == "nt" else "DejaVu Sans"


def run_gui(sb, theme="light"):
    """sb — модуль simple_backup (передаётся, чтобы не импортировать его второй раз)."""
    T = THEMES[theme]
    ctk.set_appearance_mode(T["mode"])
    cfg = sb.load_config()
    root = ctk.CTk(fg_color=T["bg"])
    root.title("Простой Бэкап %s" % sb.__version__)
    root.geometry("920x900")
    root.minsize(780, 620)
    try:
        if os.name == "nt":
            ico = os.path.join(sb.app_dir(), "icon.ico")
            os.makedirs(sb.app_dir(), exist_ok=True)
            art.save_ico(ico)
            root.iconbitmap(ico)
        else:
            from PIL import ImageTk
            root._icon_ref = ImageTk.PhotoImage(art.app_icon(64))
            root.iconphoto(True, root._icon_ref)
    except Exception:
        pass

    F = lambda size=13, bold=False: ctk.CTkFont(family=FONT, size=size, weight="bold" if bold else "normal")
    icons = {}

    def ic(name, size=18, color=None):
        key = (name, size, color)
        if key not in icons:
            img = art.glyph(name, size * 2, color or T["icon"])
            icons[key] = ctk.CTkImage(light_image=img, dark_image=img, size=(size, size))
        return icons[key]

    def button(parent, text, cmd, icon=None, primary=False, width=0, **kw):
        if primary:
            colors = dict(fg_color=T["primary"], hover_color=T["primary_hover"], text_color=T["primary_text"],
                          text_color_disabled="#3F6B52")
            img = ic(icon, 16, _rgb(T["primary_text"])) if icon else None
        else:
            colors = dict(fg_color=T["btn"], hover_color=T["btn_hover"], text_color=T["text"])
            img = ic(icon, 16) if icon else None
        return ctk.CTkButton(parent, text=text, command=cmd, image=img, corner_radius=10, height=34,
                             width=width or 0, font=F(13, primary), **colors, **kw)

    def entry(parent, var, width=0):
        return ctk.CTkEntry(parent, textvariable=var, corner_radius=8, height=32, fg_color=T["field"],
                            border_color=T["border"], text_color=T["text"], font=F(13), width=width or 140)

    def check(parent, text, var):
        return ctk.CTkCheckBox(parent, text=text, variable=var, corner_radius=6, border_width=2, font=F(13),
                               fg_color=T["accent"], hover_color=T["accent_hover"], border_color=T["muted"],
                               checkmark_color=T["accent_text"], text_color=T["text"])

    def muted(parent, text, **kw):
        return ctk.CTkLabel(parent, text=text, text_color=T["muted"], font=F(12), justify="left", anchor="w", **kw)

    # ---------- шапка
    head = ctk.CTkFrame(root, fg_color=T["header"], corner_radius=0, height=64)
    head.pack(fill="x")
    logo = ctk.CTkImage(light_image=art.app_icon(96), dark_image=art.app_icon(96), size=(40, 40))
    ctk.CTkLabel(head, text="", image=logo).pack(side="left", padx=(16, 10), pady=12)
    tbox = ctk.CTkFrame(head, fg_color="transparent")
    tbox.pack(side="left")
    ctk.CTkLabel(tbox, text="Простой Бэкап", font=F(19, True), text_color="#FFFFFF").pack(anchor="w")
    ctk.CTkLabel(tbox, text="версия %s" % sb.__version__, font=F(12), text_color="#A9C8B6").pack(anchor="w")
    status_box = ctk.CTkFrame(head, fg_color="transparent")
    status_box.pack(side="right", padx=16)
    st_copy = ctk.CTkLabel(status_box, text="", font=F(12), text_color="#FFFFFF", anchor="e")
    st_copy.pack(anchor="e")
    st_arch = ctk.CTkLabel(status_box, text="", font=F(12), text_color="#FFFFFF", anchor="e")
    st_arch.pack(anchor="e")

    body = ctk.CTkScrollableFrame(root, fg_color=T["bg"], corner_radius=0)
    body.pack(fill="both", expand=True, padx=0, pady=0)
    body.grid_columnconfigure(0, weight=1)

    def card(row, title, icon):
        c = ctk.CTkFrame(body, fg_color=T["card"], corner_radius=14, border_width=1, border_color=T["border"])
        c.grid(row=row, column=0, sticky="ew", padx=14, pady=(12 if row == 0 else 6, 6))
        c.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(c, text="  " + title, image=ic(icon, 18, _rgb(T["title"])), compound="left",
                     font=F(15, True), text_color=T["title"], anchor="w").grid(row=0, column=0, sticky="w", padx=14, pady=(10, 4))
        inner = ctk.CTkFrame(c, fg_color="transparent")
        inner.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 12))
        return inner

    def chips(parent, chosen):
        state = [i in chosen for i in range(7)]
        btns = []

        def paint(i):
            on = state[i]
            btns[i].configure(fg_color=T["accent"] if on else T["chip_off"],
                              text_color=T["accent_text"] if on else T["text"],
                              hover_color=T["accent_hover"] if on else T["btn_hover"])

        def flip(i):
            state[i] = not state[i]
            paint(i)
        for i, name in enumerate(sb.DAYS):
            b = ctk.CTkButton(parent, text=name, width=40, height=30, corner_radius=15, font=F(12, True),
                              command=lambda i=i: flip(i))
            b.pack(side="left", padx=2)
            btns.append(b)
            paint(i)
        return lambda: [i for i in range(7) if state[i]]

    # ---------- 1. ЧТО КОПИРОВАТЬ
    c1 = card(0, "1. Что копировать", "folder")
    c1.grid_columnconfigure(0, weight=1)
    c1.grid_columnconfigure(1, weight=2)
    muted(c1, "Источники").grid(row=0, column=0, sticky="w")
    folders_lbl = muted(c1, "Папки")
    folders_lbl.grid(row=0, column=1, sticky="w", padx=(12, 0))
    src_box = ctk.CTkScrollableFrame(c1, fg_color=T["field"], corner_radius=10, height=130)
    src_box.grid(row=1, column=0, sticky="nsew")
    fold_box = ctk.CTkScrollableFrame(c1, fg_color=T["field"], corner_radius=10, height=130)
    fold_box.grid(row=1, column=1, sticky="nsew", padx=(12, 0))
    r1 = ctk.CTkFrame(c1, fg_color="transparent")
    r1.grid(row=2, column=0, sticky="w", pady=(8, 0))
    r2 = ctk.CTkFrame(c1, fg_color="transparent")
    r2.grid(row=2, column=1, sticky="w", padx=(12, 0), pady=(8, 0))
    sel = {"i": 0 if cfg["sources"] else None}

    def cur_source():
        i = sel["i"]
        return cfg["sources"][i] if i is not None and i < len(cfg["sources"]) else None

    def fill_sources():
        for w in src_box.winfo_children():
            w.destroy()
        for i, s in enumerate(cfg["sources"]):
            on = i == sel["i"]
            ctk.CTkButton(src_box, text=s["path"], anchor="w", height=30, corner_radius=8, font=F(13),
                          fg_color=T["accent"] if on else "transparent",
                          text_color=T["accent_text"] if on else T["text"],
                          hover_color=T["accent_hover"] if on else T["btn_hover"],
                          image=ic("drive", 16, _rgb(T["accent_text"])) if on else ic("drive", 16),
                          command=lambda i=i: (sel.__setitem__("i", i), fill_sources())).pack(fill="x", pady=1)
        if not cfg["sources"]:
            muted(src_box, "Нажмите «Добавить»").pack(pady=10)
        fill_folders()

    def fill_folders():
        for w in fold_box.winfo_children():
            w.destroy()
        s = cur_source()
        if not s:
            folders_lbl.configure(text="Папки")
            return
        folders_lbl.configure(text="Папки в «%s»  ·  отметьте, что копировать" % s["name"])
        present = sb.list_subfolders(s["path"])
        if not os.path.isdir(s["path"]):
            ctk.CTkLabel(fold_box, text="⚠ Источник сейчас недоступен", text_color=T["danger"], font=F(13)).pack(anchor="w")
        chosen = {f.lower() for f in s["folders"]}
        known = {k.lower() for k in s.get("known", [])}
        names = list(present) + [f for f in s["folders"] if f not in present]
        for f in names:
            v = ctk.BooleanVar(value=f.lower() in chosen)
            note = "" if f in present else "   — не найдена!"
            if f in present and f.lower() not in known:
                note = "   — новая"
            cb = check(fold_box, f + note, v)
            cb.configure(command=lambda f=f, v=v: toggle(f, v.get()))
            cb.pack(anchor="w", pady=2)
        s["known"] = sorted(set(s.get("known", [])) | set(present), key=str.lower)

    def toggle(f, on):
        s = cur_source()
        s["folders"] = [x for x in s["folders"] if x.lower() != f.lower()] + ([f] if on else [])

    def add_source():
        p = filedialog.askdirectory(title="Выберите папку-источник")
        if not p:
            return
        p = sb.norm(p)
        if any(sb.same_or_inside(p, s["path"]) or sb.same_or_inside(s["path"], p) for s in cfg["sources"]):
            messagebox.showwarning("Источник", "Эта папка уже входит в другой источник (или наоборот).")
            return
        present = sb.list_subfolders(p)
        cfg["sources"].append({"path": p, "name": sb.source_name(p, [s["name"] for s in cfg["sources"]]),
                               "folders": list(present), "known": list(present)})
        sel["i"] = len(cfg["sources"]) - 1
        fill_sources()

    def remove_source():
        s = cur_source()
        if s and messagebox.askyesno("Источник", "Убрать источник %s из списка?\n(Файлы не удаляются.)" % s["path"]):
            cfg["sources"].remove(s)
            sel["i"] = 0 if cfg["sources"] else None
            fill_sources()

    def set_all(on):
        s = cur_source()
        if s:
            s["folders"] = sb.list_subfolders(s["path"]) if on else []
            fill_folders()

    button(r1, "Добавить", add_source, "plus").pack(side="left")
    button(r1, "Убрать", remove_source, "minus").pack(side="left", padx=6)
    button(r2, "Отметить все", lambda: set_all(True), "check").pack(side="left")
    button(r2, "Снять все", lambda: set_all(False)).pack(side="left", padx=6)
    button(r2, "Обновить", fill_folders, "refresh").pack(side="left")

    # ---------- 2. ЧТО ИСКЛЮЧИТЬ
    c2 = card(1, "2. Что исключить", "block")
    c2.grid_columnconfigure(1, weight=1)
    video_var = ctk.BooleanVar(value=cfg["skip_video"])
    check(c2, "Видео", video_var).grid(row=0, column=0, sticky="w")
    ext_var = ctk.StringVar(value=cfg["video_ext"])
    entry(c2, ext_var).grid(row=0, column=1, columnspan=2, sticky="ew", padx=(10, 0))
    muted(c2, "Папки").grid(row=1, column=0, sticky="nw", pady=(10, 0))
    excl_box = ctk.CTkFrame(c2, fg_color=T["field"], corner_radius=10)
    excl_box.grid(row=1, column=1, sticky="ew", padx=(10, 0), pady=(10, 0))
    eb = ctk.CTkFrame(c2, fg_color="transparent")
    eb.grid(row=1, column=2, sticky="n", padx=(10, 0), pady=(10, 0))
    excl_sel = {"i": None}

    def fill_excl():
        for w in excl_box.winfo_children():
            w.destroy()
        for i, x in enumerate(cfg["exclude_dirs"]):
            on = excl_sel["i"] == i
            ctk.CTkButton(excl_box, text=x, anchor="w", height=26, corner_radius=8, font=F(12),
                          fg_color=T["btn_hover"] if on else "transparent", hover_color=T["btn_hover"],
                          text_color=T["text"], command=lambda i=i: (excl_sel.__setitem__("i", i), fill_excl())
                          ).pack(fill="x", padx=4, pady=1)
        if not cfg["exclude_dirs"]:
            muted(excl_box, "Нет исключённых папок").pack(anchor="w", padx=10, pady=6)

    def add_excl():
        s = cur_source()
        p = filedialog.askdirectory(title="Какую папку не копировать?", initialdir=s["path"] if s else None)
        if not p:
            return
        p = sb.norm(p)
        if not any(sb.same_or_inside(p, s2["path"]) for s2 in cfg["sources"]):
            messagebox.showwarning("Исключение", "Эта папка не находится внутри ни одного источника.")
            return
        if p not in cfg["exclude_dirs"]:
            cfg["exclude_dirs"].append(p)
        fill_excl()

    def del_excl():
        i = excl_sel["i"]
        if i is not None and i < len(cfg["exclude_dirs"]):
            del cfg["exclude_dirs"][i]
        excl_sel["i"] = None
        fill_excl()

    button(eb, "Исключить папку", add_excl, "plus").pack(fill="x")
    button(eb, "Убрать", del_excl, "minus").pack(fill="x", pady=(6, 0))

    # ---------- 3. КУДА КОПИРОВАТЬ И КОГДА
    c3 = card(2, "3. Куда копировать и когда", "drive")
    c3.grid_columnconfigure(1, weight=1)
    dest_var = ctk.StringVar(value=cfg["dest"])
    muted(c3, "Бэкап в").grid(row=0, column=0, sticky="w")
    entry(c3, dest_var).grid(row=0, column=1, sticky="ew", padx=10)
    button(c3, "Обзор", lambda: browse(dest_var, "Куда копировать"), "folder").grid(row=0, column=2)
    kp = ctk.CTkFrame(c3, fg_color="transparent")
    kp.grid(row=0, column=3, padx=(14, 0))
    muted(kp, "Хранить").pack(side="left")
    days_var = ctk.StringVar(value=str(cfg["keep_days"]))
    entry(kp, days_var, 46).pack(side="left", padx=6)
    muted(kp, "дн.").pack(side="left")
    cr = ctk.CTkFrame(c3, fg_color="transparent")
    cr.grid(row=1, column=0, columnspan=4, sticky="w", pady=(10, 0))
    copy_sched = ctk.BooleanVar(value=cfg["copy_schedule"])
    check(cr, "По расписанию", copy_sched).pack(side="left", padx=(0, 10))
    copy_days = chips(cr, cfg["copy_days"])
    ctk.CTkLabel(cr, text="", image=ic("clock", 16, _rgb(T["muted"]))).pack(side="left", padx=(12, 4))
    copy_time = ctk.StringVar(value=cfg["copy_time"])
    entry(cr, copy_time, 64).pack(side="left")

    # ---------- 4. ЧТО АРХИВИРОВАТЬ
    c4 = card(3, "4. Что архивировать", "box")
    arch_on = ctk.BooleanVar(value=cfg["archive_enabled"])
    ac = check(c4, "Архивировать копии в 7z", arch_on)
    ac.configure(font=F(13, True))
    ac.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 4))
    mode_var = ctk.StringVar(value=cfg["archive_mode"])

    def radio(text, value, row):
        ctk.CTkRadioButton(c4, text=text, value=value, variable=mode_var, font=F(13), text_color=T["text"],
                           fg_color=T["accent"], hover_color=T["accent_hover"], border_color=T["muted"]
                           ).grid(row=row, column=0, sticky="w", padx=(4, 10), pady=4)
    radio("Последнюю удачную копию", "latest", 1)
    radio("Копию за день недели", "weekday", 2)
    wd_var = ctk.StringVar(value=sb.DAYS_FULL[int(cfg["archive_weekday"])])
    opt = dict(fg_color=T["field"], button_color=T["btn"], button_hover_color=T["btn_hover"], text_color=T["text"],
               dropdown_fg_color=T["card"], dropdown_text_color=T["text"], dropdown_hover_color=T["btn_hover"],
               corner_radius=8, font=F(13), dropdown_font=F(13))
    ctk.CTkOptionMenu(c4, values=sb.DAYS_FULL, variable=wd_var, width=170, **opt).grid(row=2, column=1, sticky="w")
    muted(c4, "самая свежая удачная копия за этот день").grid(row=2, column=2, sticky="w", padx=10)
    radio("Конкретную копию", "date", 3)
    date_var = ctk.StringVar()
    date_menu = ctk.CTkOptionMenu(c4, values=["—"], variable=date_var, width=300, **opt)
    date_menu.grid(row=3, column=1, columnspan=2, sticky="w")
    date_map = {}

    def fill_dates():
        tmp_cfg = dict(cfg, dest=sb.norm(dest_var.get()))
        st = sb.load_state()
        date_map.clear()
        values = []
        for d in reversed(sb.copies_on_disk(tmp_cfg)):
            info = st["copies"].get(d, {})
            mark = "✓ готова" if info.get("status") == "OK" else "✗ неполная"
            if info.get("archived"):
                mark += ", в архиве"
            label = "%s   %s" % (sb.fmt_date(d), mark)
            date_map[label] = d
            values.append(label)
        date_menu.configure(values=values or ["нет копий"])
        cur = [lbl for lbl, d in date_map.items() if d == cfg["archive_date"]]
        date_var.set(cur[0] if cur else (sb.fmt_date(cfg["archive_date"]) + "  (нет на диске)"
                                         if cfg["archive_date"] else "выберите копию"))

    ar = ctk.CTkFrame(c4, fg_color="transparent")
    ar.grid(row=4, column=0, columnspan=3, sticky="w", pady=(10, 0))
    arch_sched = ctk.BooleanVar(value=cfg["archive_schedule"])
    check(ar, "По расписанию", arch_sched).pack(side="left", padx=(0, 10))
    arch_days = chips(ar, cfg["archive_days"])
    ctk.CTkLabel(ar, text="", image=ic("clock", 16, _rgb(T["muted"]))).pack(side="left", padx=(12, 4))
    arch_time = ctk.StringVar(value=cfg["archive_time"])
    entry(ar, arch_time, 64).pack(side="left")
    muted(c4, "Если в это время идёт копирование, архивация дождётся его конца. Неполные копии не архивируются."
          ).grid(row=5, column=0, columnspan=3, sticky="w", pady=(8, 0))

    # ---------- 5. КУДА ОТПРАВИТЬ АРХИВ
    c5 = card(4, "5. Куда отправить архив", "send")
    c5.grid_columnconfigure(1, weight=1)
    arch_dest = ctk.StringVar(value=cfg["archive_dest"])
    muted(c5, "Архив на").grid(row=0, column=0, sticky="w")
    entry(c5, arch_dest).grid(row=0, column=1, sticky="ew", padx=10)
    button(c5, "Обзор", lambda: browse(arch_dest, "Куда отправлять архив"), "folder").grid(row=0, column=2)
    seven_lbl = muted(c5, "")
    seven_lbl.grid(row=0, column=3, padx=(14, 0))
    muted(c5, "Архив сначала собирается во временный файл и проверяется. Под настоящим именем появляется только "
              "проверенный, а когда всё готово, рядом создаётся _ГОТОВО.txt.", wraplength=760
          ).grid(row=1, column=0, columnspan=4, sticky="w", pady=(8, 0))

    def refresh_7z():
        ok = bool(sb.find_7z(cfg))
        seven_lbl.configure(text="✓ 7-Zip найден" if ok else "✗ 7-Zip не найден",
                            text_color=T["accent"] if ok else T["danger"])

    # ---------- журнал
    c6 = card(5, "Журнал", "log")
    log_txt = ctk.CTkTextbox(c6, height=150, fg_color=T["log_bg"], text_color=T["log_text"], corner_radius=10,
                             font=ctk.CTkFont(family="Consolas" if os.name == "nt" else "DejaVu Sans Mono", size=12))
    log_txt.pack(fill="x")
    log_txt.configure(state="disabled")

    # ---------- нижняя панель
    bar = ctk.CTkFrame(root, fg_color=T["header"], corner_radius=0, height=64)
    bar.pack(fill="x", side="bottom")
    bar_in = ctk.CTkFrame(bar, fg_color="transparent")
    bar_in.pack(fill="x", padx=14, pady=12)

    def browse(var, title):
        p = filedialog.askdirectory(title=title)
        if p:
            var.set(sb.norm(p))

    msgs = queue.Queue()
    stop = threading.Event()
    worker = {"t": None}

    def refresh_status():
        st = sb.load_state()
        st_copy.configure(text="Копирование: " + (st.get("last_copy") or "ещё не было"))
        st_arch.configure(text="Архивация: " + (st.get("last_archive") or "ещё не было"))
        fill_dates()

    def parse_time(var, what_):
        try:
            return dt.datetime.strptime(var.get().strip(), "%H:%M").strftime("%H:%M")
        except ValueError:
            raise ValueError("Время %s укажите как ЧЧ:ММ, например 02:00." % what_)

    def collect():
        cfg["skip_video"] = video_var.get()
        cfg["video_ext"] = ext_var.get().strip()
        cfg["dest"] = sb.norm(dest_var.get())
        try:
            cfg["keep_days"] = max(1, int(days_var.get()))
        except ValueError:
            raise ValueError("Число дней хранения должно быть целым числом.")
        cfg["copy_schedule"] = copy_sched.get()
        cfg["copy_days"] = copy_days()
        cfg["copy_time"] = parse_time(copy_time, "копирования")
        cfg["archive_enabled"] = arch_on.get()
        cfg["archive_mode"] = mode_var.get()
        cfg["archive_weekday"] = sb.DAYS_FULL.index(wd_var.get())
        if date_var.get() in date_map:
            cfg["archive_date"] = date_map[date_var.get()]
        cfg["archive_schedule"] = arch_sched.get()
        cfg["archive_days"] = arch_days()
        cfg["archive_time"] = parse_time(arch_time, "архивации")
        cfg["archive_dest"] = sb.norm(arch_dest.get())
        if cfg["archive_enabled"] and not sb.find_7z(cfg):
            if messagebox.askyesno("7-Zip", "7-Zip не найден. Указать путь к 7z.exe?"):
                p = filedialog.askopenfilename(title="Где 7z.exe?", filetypes=[("7z.exe", "7z.exe")])
                if p:
                    cfg["sevenzip"] = sb.norm(p)
            refresh_7z()
        sb.save_json(sb.config_file(), cfg)

    def save():
        try:
            collect()
        except ValueError as e:
            messagebox.showerror("Ошибка", str(e))
            return
        problems = sb.check_copy_config(cfg) + (sb.check_archive_config(cfg) if cfg["archive_enabled"] else [])
        ok, out = sb.apply_schedule(cfg)
        msg = "Копирование: %s.\nАрхивация: %s." % (
            sb.schedule_text(cfg["copy_schedule"], cfg["copy_days"], cfg["copy_time"]),
            sb.schedule_text(cfg["archive_schedule"], cfg["archive_days"], cfg["archive_time"])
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
        p = os.path.join(sb.norm(dest_var.get()), "logs") if dest_var.get().strip() else ""
        if p and os.path.isdir(p) and os.name == "nt":
            os.startfile(p)
        else:
            messagebox.showinfo("Журналы", "Журналов пока нет. Они появятся в папке logs внутри «Бэкап в».")

    copy_btn = button(bar_in, "Копировать сейчас", lambda: start(sb.run_copy, sb.check_copy_config), "play", primary=True)
    copy_btn.pack(side="left")
    arch_btn = button(bar_in, "Архивировать сейчас", lambda: start(sb.run_archive, sb.check_archive_config), "box",
                      primary=True)
    arch_btn.pack(side="left", padx=8)
    stop_btn = button(bar_in, "Стоп", stop.set, "stop", state="disabled")
    stop_btn.pack(side="left")
    button(bar_in, "Открыть журналы", open_logs, "log").pack(side="right")
    button(bar_in, "Сохранить", save, "save").pack(side="right", padx=8)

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


def _rgb(hex_color):
    if isinstance(hex_color, tuple):
        return hex_color
    if not hex_color:
        return None
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
