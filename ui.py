# -*- coding: utf-8 -*-
"""Окно программы «Простой Бэкап» (customtkinter): окно, пароль, трей, работа в фоне."""
import datetime as dt
import json
import os
import queue
import sys
import threading
import time
from tkinter import filedialog, messagebox

import customtkinter as ctk

import art
import security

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


def run_gui(sb, theme="light", tray_only=False):
    """
    sb — модуль simple_backup (передаётся, чтобы не импортировать его второй раз).
    tray_only — запуск вместе с Windows: сразу в трей, без окна и без пароля.
    """
    T = THEMES[theme]
    gui_lock = sb.try_lock("gui.lock")  # программа с окном/треем запущена только один раз
    if gui_lock is None:
        if not tray_only:
            import tkinter as tk
            r = tk.Tk()
            r.withdraw()
            messagebox.showinfo(sb.load_config().get("app_title") or sb.APP_TITLE, "Программа уже запущена. Её значок — в трее, у часов.")
            r.destroy()
        return
    cfg = sb.load_config()
    if tray_only and cfg["_status"] != "ok":
        sb.release_lock(gui_lock)
        return
    ctk.set_appearance_mode(T["mode"])
    root = ctk.CTk(fg_color=T["bg"])
    root.withdraw()  # окно покажем только после проверки пароля
    ico_path = {"p": None}

    def app_title():
        return (cfg.get("app_title") or "").strip() or sb.APP_TITLE
    root.title(app_title())
    root.geometry("920x900")
    root.minsize(780, 620)
    try:
        if os.name == "nt":
            ico = os.path.join(sb.app_dir(), "icon.ico")
            os.makedirs(sb.app_dir(), exist_ok=True)
            art.save_ico(ico)
            root.iconbitmap(ico)
            ico_path["p"] = ico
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
    head_title = ctk.CTkLabel(tbox, text=app_title(), font=F(19, True), text_color="#FFFFFF")
    head_title.pack(anchor="w")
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
    muted(c2, "Типы файлов: отметьте группу, расширения можно поправить").grid(row=0, column=0, columnspan=3,
                                                                                sticky="w", pady=(0, 4))
    group_vars = {}
    for gi, (key, label, _) in enumerate(sb.EXCLUDE_GROUPS, 1):
        on = ctk.BooleanVar(value=bool(cfg.get("skip_" + key)))
        ext = ctk.StringVar(value=cfg.get(key + "_ext", ""))
        check(c2, label, on).grid(row=gi, column=0, sticky="w", pady=2)
        entry(c2, ext).grid(row=gi, column=1, columnspan=2, sticky="ew", padx=(10, 0), pady=2)
        group_vars[key] = (on, ext)
    gr = len(sb.EXCLUDE_GROUPS) + 1
    muted(c2, "Свои расширения").grid(row=gr, column=0, sticky="w", pady=(8, 0))
    own_var = ctk.StringVar(value=cfg.get("own_ext", ""))
    entry(c2, own_var).grid(row=gr, column=1, columnspan=2, sticky="ew", padx=(10, 0), pady=(8, 0))
    muted(c2, "Через пробел, например: psd dwg mp3. Работают всегда, даже если группа выключена.").grid(
        row=gr + 1, column=1, columnspan=2, sticky="w", padx=(10, 0))
    muted(c2, "Папки").grid(row=gr + 2, column=0, sticky="nw", pady=(10, 0))
    excl_box = ctk.CTkFrame(c2, fg_color=T["field"], corner_radius=10)
    excl_box.grid(row=gr + 2, column=1, sticky="ew", padx=(10, 0), pady=(10, 0))
    eb = ctk.CTkFrame(c2, fg_color="transparent")
    eb.grid(row=gr + 2, column=2, sticky="n", padx=(10, 0), pady=(10, 0))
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
    nr = ctk.CTkFrame(c3, fg_color="transparent")
    nr.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(10, 0))
    muted(nr, "Название копии").pack(side="left")
    prefix_var = ctk.StringVar(value=cfg.get("name_prefix", sb.PREFIX))
    entry(nr, prefix_var, 150).pack(side="left", padx=10)
    name_preview = muted(nr, "")
    name_preview.pack(side="left")

    def upd_preview(*_):
        name_preview.configure(text="папка копии: %s" % sb.copy_name({"name_prefix": prefix_var.get().strip()},
                                                                      dt.date.today().isoformat()))
    prefix_var.trace_add("write", upd_preview)
    upd_preview()
    res_var = ctk.BooleanVar(value=bool(cfg.get("resume_on_logon", True)))
    check(c3, "После входа в Windows докопировать прерванную или пропущенную копию (и архивацию)", res_var
          ).grid(row=7, column=0, columnspan=4, sticky="w", pady=(10, 0))
    sub_var = ctk.BooleanVar(value=bool(cfg.get("source_subfolder")))
    check(c3, "Создавать папку источника в копии (иначе папки лежат сразу в копии)", sub_var
          ).grid(row=3, column=0, columnspan=4, sticky="w", pady=(10, 0))
    muted(c3, "Журналы в").grid(row=4, column=0, sticky="w", pady=(10, 0))
    logdir_var = ctk.StringVar(value=cfg.get("log_dir", ""))
    entry(c3, logdir_var).grid(row=4, column=1, sticky="ew", padx=10, pady=(10, 0))
    log_preview = muted(c3, "")
    log_preview.grid(row=5, column=1, columnspan=3, sticky="w", padx=10)

    def upd_logs(*_):
        if logdir_var.get().strip():
            log_preview.configure(text="журналы пишутся в эту папку")
        else:
            d = sb.norm(dest_var.get())
            log_preview.configure(text="пусто = по умолчанию: " + (os.path.join(d, "logs") if d else
                                                                   "папка logs внутри «Бэкап в»"))
    lk = ctk.CTkFrame(c3, fg_color="transparent")
    lk.grid(row=6, column=1, columnspan=3, sticky="w", padx=10, pady=(8, 0))
    muted(lk, "Хранить журналы").pack(side="left")
    logdays_var = ctk.StringVar(value=str(cfg.get("log_keep_days", 30)))
    entry(lk, logdays_var, 46).pack(side="left", padx=6)
    muted(lk, "дн.").pack(side="left")
    button(lk, "Очистить журналы", lambda: clear_logs(), "minus").pack(side="left", padx=(14, 0))
    logdir_var.trace_add("write", upd_logs)
    dest_var.trace_add("write", upd_logs)
    upd_logs()
    lb = ctk.CTkFrame(c3, fg_color="transparent")
    lb.grid(row=4, column=2, columnspan=2, sticky="w", pady=(10, 0))
    button(lb, "Обзор", lambda: browse(logdir_var, "Куда писать журналы"), "folder").pack(side="left")

    def default_logs():
        logdir_var.set("")
        root.focus_set()
    button(lb, "По умолчанию", default_logs).pack(side="left", padx=(8, 0))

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

    inc_on = ctk.BooleanVar(value=bool(cfg.get("archive_incomplete")))
    check(c4, "Архивировать и неполные копии (с ошибками копирования)", inc_on).grid(
        row=4, column=0, columnspan=3, sticky="w", pady=(10, 0))
    ar = ctk.CTkFrame(c4, fg_color="transparent")
    ar.grid(row=6, column=0, columnspan=3, sticky="w", pady=(10, 0))
    arch_sched = ctk.BooleanVar(value=cfg["archive_schedule"])
    check(ar, "По расписанию", arch_sched).pack(side="left", padx=(0, 10))
    arch_days = chips(ar, cfg["archive_days"])
    ctk.CTkLabel(ar, text="", image=ic("clock", 16, _rgb(T["muted"]))).pack(side="left", padx=(12, 4))
    arch_time = ctk.StringVar(value=cfg["archive_time"])
    entry(ar, arch_time, 64).pack(side="left")
    muted(c4, "Если в это время идёт копирование, архивация дождётся его конца. Неполные копии архивируются, только "
              "если отмечено выше; рядом с таким архивом в _ГОТОВО.txt будет пометка и список не скопированных файлов.",
          wraplength=820).grid(row=7, column=0, columnspan=3, sticky="w", pady=(8, 0))

    # ---------- 5. КУДА ОТПРАВИТЬ АРХИВ
    c5 = card(4, "5. Куда отправить архив", "send")
    c5.grid_columnconfigure(1, weight=1)
    arch_dest = ctk.StringVar(value=cfg["archive_dest"])
    muted(c5, "Архив на").grid(row=0, column=0, sticky="w")
    entry(c5, arch_dest).grid(row=0, column=1, sticky="ew", padx=10)
    button(c5, "Обзор", lambda: browse(arch_dest, "Куда отправлять архив"), "folder").grid(row=0, column=2)
    seven_lbl = muted(c5, "")
    seven_lbl.grid(row=0, column=3, padx=(14, 0))
    lay_names = dict(sb.ARCHIVE_LAYOUTS)
    lay_var = ctk.StringVar(value=lay_names.get(cfg.get("archive_layout", "year"), "По годам"))
    muted(c5, "Раскладывать").grid(row=1, column=0, sticky="w", pady=(10, 0))
    ctk.CTkOptionMenu(c5, values=[n for _, n in sb.ARCHIVE_LAYOUTS], variable=lay_var, width=220, **opt
                      ).grid(row=1, column=1, sticky="w", padx=10, pady=(10, 0))
    arch_preview = muted(c5, "")
    arch_preview.grid(row=2, column=1, columnspan=3, sticky="w", padx=10, pady=(4, 0))

    def layout_key():
        return {n: k for k, n in sb.ARCHIVE_LAYOUTS}.get(lay_var.get(), "year")

    def upd_arch_preview(*_):
        d = sb.norm(arch_dest.get())
        if not d:
            arch_preview.configure(text="укажите, куда отправлять архив")
            return
        today = dt.date.today().isoformat()
        name = sb.copy_name({"name_prefix": prefix_var.get().strip()}, today)
        p = sb.archive_target(dict(cfg, archive_dest=d, archive_layout=layout_key()), today, name)
        arch_preview.configure(text="архив будет в: " + os.path.join(p, "<папка>.7z"))
    for v in (arch_dest, lay_var, prefix_var):
        v.trace_add("write", upd_arch_preview)
    upd_arch_preview()
    muted(c5, "Год и месяц берутся по дате копии. Если папка месяца уже есть (например, «11. Noyabr»), архив ляжет в неё. "
              "Архив сначала собирается во временный файл и проверяется. Под настоящим именем появляется только "
              "проверенный, а когда всё готово, рядом создаётся _ГОТОВО.txt.", wraplength=760
          ).grid(row=3, column=0, columnspan=4, sticky="w", pady=(8, 0))

    def refresh_7z():
        ok = bool(sb.find_7z(cfg))
        seven_lbl.configure(text="✓ 7-Zip найден" if ok else "✗ 7-Zip не найден",
                            text_color=T["accent"] if ok else T["danger"])

    # ---------- 6. ПРОГРАММА
    cP = card(5, "6. Программа", "lock")
    cP.grid_columnconfigure(0, weight=1)
    pw_on = ctk.BooleanVar(value=cfg["password_enabled"])
    tray_on = ctk.BooleanVar(value=cfg["tray_enabled"])
    bg_on = ctk.BooleanVar(value=cfg["background"])
    auto_on = ctk.BooleanVar(value=cfg["autostart"])

    def opt_row(r, var, text, note):
        check(cP, text, var).grid(row=r * 2, column=0, sticky="w", pady=(8 if r else 0, 0))
        muted(cP, note, wraplength=640).grid(row=r * 2 + 1, column=0, columnspan=2, sticky="w", padx=(32, 0))

    opt_row(0, pw_on, "Пароль", "Спрашивается при открытии окна (и из трея), при запуске копирования или архивации "
                                "вручную, при выходе и при отключении автозапуска. Бэкапы по расписанию идут без пароля.")
    opt_row(1, tray_on, "Сворачивать в трей", "Кнопка «свернуть» прячет окно в трей (значок у часов). "
                                              "Меню значка: открыть, копировать, архивировать, выход.")
    opt_row(2, bg_on, "Работать в фоне", "Крестик не закрывает программу, она остаётся в трее. Цвет значка: зелёный — "
                                         "всё хорошо, жёлтый — идёт бэкап, красный — ошибка. После бэкапа — уведомление.")
    opt_row(3, auto_on, "Запускать вместе с Windows", "Программа стартует сама, сразу в трей, без пароля.")
    button(cP, "Сменить пароль", lambda: change_password(), "lock").grid(row=0, column=1, sticky="e")
    nm = ctk.CTkFrame(cP, fg_color="transparent")
    nm.grid(row=8, column=0, columnspan=2, sticky="ew", pady=(12, 0))
    nm.grid_columnconfigure(1, weight=1)
    muted(nm, "Название программы").grid(row=0, column=0, sticky="w")
    name_var = ctk.StringVar(value=app_title())
    entry(nm, name_var).grid(row=0, column=1, sticky="ew", padx=10)
    muted(nm, "Подсказка в трее").grid(row=1, column=0, sticky="w", pady=(8, 0))
    tip_var = ctk.StringVar(value=cfg.get("tray_tip", ""))
    entry(nm, tip_var).grid(row=1, column=1, sticky="ew", padx=10, pady=(8, 0))
    muted(nm, "Название видно в заголовке окна, на панели задач, в шапке и в уведомлениях. Подсказка видна при "
              "наведении на значок в трее; пусто = без подсказки.", wraplength=640).grid(
        row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))

    # ---------- журнал
    c6 = card(6, "Журнал", "log")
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
    dlg = {"open": 0}
    logo_big = ctk.CTkImage(light_image=art.app_icon(128), dark_image=art.app_icon(128), size=(64, 64))

    # ---------- окна ввода кода и пароля
    def dialog(title, subtitle, fields, ok_text, check_fn, extra=None, show_value=None):
        """fields: [(подпись, скрыть_ввод)]. check_fn(значения) -> текст ошибки или None.
        Возвращает список значений, результат extra-действия или None (окно закрыли)."""
        win = ctk.CTkToplevel(root, fg_color=T["card"])
        win.title(app_title())
        win.resizable(False, False)
        win.attributes("-topmost", True)
        if ico_path["p"]:
            win.after(250, lambda: win.iconbitmap(ico_path["p"]))
        res = {"v": None, "extra": False}
        ctk.CTkLabel(win, text="", image=logo_big).pack(pady=(22, 6))
        ctk.CTkLabel(win, text=title, font=F(18, True), text_color=T["text"]).pack(padx=30)
        if subtitle:
            ctk.CTkLabel(win, text=subtitle, font=F(12), text_color=T["muted"], wraplength=320,
                         justify="center").pack(padx=30, pady=(4, 10))
        vars_, entries = [], []
        for label, secret in fields:
            ctk.CTkLabel(win, text=label, font=F(12), text_color=T["muted"]).pack(anchor="w", padx=30)
            v = ctk.StringVar()
            e = ctk.CTkEntry(win, textvariable=v, show="•" if secret else "", width=320, height=36, corner_radius=8,
                             fg_color=T["field"], border_color=T["border"], text_color=T["text"], font=F(14))
            e.pack(padx=30, pady=(2, 8))
            vars_.append(v)
            entries.append(e)
        if show_value:
            v = ctk.StringVar(value=show_value)
            ctk.CTkEntry(win, textvariable=v, width=320, height=44, corner_radius=8, justify="center",
                         fg_color=T["field"], border_color=T["accent"], text_color=T["text"],
                         font=ctk.CTkFont(family="Consolas" if os.name == "nt" else "DejaVu Sans Mono",
                                          size=20, weight="bold")).pack(padx=30, pady=(2, 8))
        err = ctk.CTkLabel(win, text="", text_color=T["danger"], font=F(12), wraplength=320)
        err.pack(padx=30)

        def ok(*_):
            vals = [v.get() for v in vars_]
            e = check_fn(vals) if check_fn else None
            if e:
                err.configure(text=e)
                return
            res["v"] = vals
            win.destroy()

        button(win, ok_text, ok, "play", primary=True, width=320).pack(padx=30, pady=(4, 6))
        if extra:
            ctk.CTkButton(win, text=extra[0], command=lambda: (res.__setitem__("extra", True), win.destroy()),
                          fg_color="transparent", hover_color=T["btn_hover"], text_color=T["muted"],
                          font=F(12)).pack(pady=(0, 16))
        else:
            ctk.CTkLabel(win, text="").pack(pady=2)
        win.bind("<Return>", ok)
        win.protocol("WM_DELETE_WINDOW", win.destroy)

        def focus():
            win.update_idletasks()
            w, h = win.winfo_reqwidth(), win.winfo_reqheight()
            win.geometry("+%d+%d" % ((win.winfo_screenwidth() - w) // 2, (win.winfo_screenheight() - h) // 3))
            win.lift()
            win.focus_force()
            if entries:
                entries[0].focus_set()
        win.after(200, focus)
        dlg["open"] += 1
        try:
            win.grab_set()
        except Exception:
            pass
        root.wait_window(win)
        dlg["open"] -= 1
        if res["extra"] and extra:
            return extra[1]()
        return res["v"]

    def check_new_pw(a, b):
        if len(a) < 4:
            return "Пароль должен быть не короче 4 символов."
        if a != b:
            return "Пароли не совпадают."
        return None

    def show_recovery(code):
        dialog("Код восстановления", "Запишите этот код и храните отдельно от компьютера. Он нужен, если вы "
               "забудете пароль. Больше программа его не покажет.", [], "Я записал код", None, show_value=code)

    def set_new_password(pw):
        cfg["password"] = security.make_secret(pw)
        code = security.new_recovery_code()
        cfg["recovery"] = security.make_secret(code)
        sb.save_config(cfg)
        show_recovery(code)

    def recover():
        def chk(vals):
            if not security.check_recovery(vals[0], cfg.get("recovery")):
                return "Неверный код восстановления."
            return check_new_pw(vals[1], vals[2])
        r = dialog("Восстановление пароля", "Введите код восстановления, который программа показала при установке, "
                   "и новый пароль.", [("Код восстановления", False), ("Новый пароль", True),
                                        ("Повторите пароль", True)], "Сменить пароль", chk)
        if not r:
            return False
        set_new_password(r[1])
        return True

    fails = {"n": 0, "until": 0.0}

    def ask_password(reason, force=False):
        """True, если пароль верный (или пароль выключен)."""
        if not cfg.get("password") or not (cfg.get("password_enabled") or force):
            return True

        def chk(vals):
            left = fails["until"] - time.time()
            if left > 0:
                return "Слишком много попыток. Подождите %d сек." % (left + 1)
            if security.check_secret(vals[0], cfg["password"]):
                fails["n"] = 0
                return None
            fails["n"] += 1
            if fails["n"] >= 5:
                fails["n"], fails["until"] = 0, time.time() + 30
            return "Неверный пароль."
        r = dialog(app_title(), reason, [("Пароль", True)], "Продолжить", chk, extra=("Забыли пароль?", recover))
        return bool(r)

    def change_password():
        def chk(vals):
            if not security.check_secret(vals[0], cfg.get("password")):
                return "Текущий пароль неверный."
            return check_new_pw(vals[1], vals[2])
        r = dialog("Смена пароля", "", [("Текущий пароль", True), ("Новый пароль", True), ("Повторите пароль", True)],
                   "Сменить пароль", chk)
        if r:
            set_new_password(r[1])

    def install(reason):
        def chk(vals):
            if not security.check_install_code(vals[0]):
                return "Неверный код установки."
            return check_new_pw(vals[1], vals[2])
        r = dialog("Установка программы", reason, [("Код установки", False), ("Придумайте пароль", True),
                                                    ("Повторите пароль", True)], "Установить", chk)
        if not r:
            return False
        cfg["machine"] = security.machine_id()
        cfg["password_enabled"] = True
        pw_on.set(True)
        set_new_password(r[1])
        return True

    # ---------- трей
    tray = {"icon": None, "status": None}
    seen = {}

    def tray_wanted():
        return cfg["tray_enabled"] or cfg["background"] or cfg["autostart"] or tray_only

    def tray_text():
        st = sb.load_state()
        return "Копирование: %s" % (st.get("last_copy") or "ещё не было")

    def start_tray():
        if tray["icon"] or not tray_wanted():
            return
        try:
            import pystray

            def act(name):
                return lambda icon, item: msgs.put(("tray", name))
            menu = pystray.Menu(
                pystray.MenuItem("Открыть", act("open"), default=True),
                pystray.MenuItem("Копировать сейчас", act("copy")),
                pystray.MenuItem("Архивировать сейчас", act("archive")),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(lambda item: tray_text(), None, enabled=False),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Выход", act("exit")))
            icon = pystray.Icon("SimpleBackup", art.tray_icon("ok"), tray_tip(), menu)
            icon.run_detached()
            tray["icon"] = icon
        except Exception as e:  # трей недоступен: программа работает с обычным окном
            tray["icon"] = None
            msgs.put(("log", "Значок в трее недоступен: %r" % e))

    def tray_tip():
        return (cfg.get("tray_tip") or "").strip()

    def apply_names():
        root.title(app_title())
        head_title.configure(text=app_title())
        if tray["icon"]:
            try:
                tray["icon"].title = tray_tip()
            except Exception:
                pass

    def stop_tray():
        if tray["icon"]:
            try:
                tray["icon"].stop()
            except Exception:
                pass
            tray["icon"] = None

    def monitor():
        icon = tray["icon"]
        if icon:
            st = sb.load_state()
            running = sb.is_busy() or bool(worker["t"] and worker["t"].is_alive())
            err = any("ОШИБКА" in (st.get(k) or "") for k in ("last_copy", "last_archive"))
            status = "busy" if running else ("error" if err else "ok")
            if status != tray["status"]:
                icon.icon = art.tray_icon(status)
                tray["status"] = status
            note = st.get("notice") or ""
            if "notice" in seen and note and note != seen["notice"] and cfg["background"]:
                try:
                    icon.notify(note.split("|", 1)[-1], app_title())
                except Exception:
                    pass
            seen["notice"] = note
            for key, label in (("last_copy", "Копирование"), ("last_archive", "Архивация")):
                v = st.get(key) or ""
                if key in seen and v and v != seen[key] and cfg["background"]:
                    try:
                        icon.notify("%s: %s" % (label, v), app_title())
                    except Exception:
                        pass
                seen[key] = v
        root.after(5000, monitor)

    def show_window():
        if root.state() == "normal":
            root.lift()
            return
        if not ask_password("Введите пароль, чтобы открыть программу"):
            return
        root.deiconify()
        root.lift()
        root.focus_force()

    def hide_to_tray():
        if tray["icon"]:
            root.withdraw()

    def quit_app():
        stop.set()
        if worker["t"] and worker["t"].is_alive():
            worker["t"].join(timeout=15)
        stop_tray()
        sb.release_lock(gui_lock)
        root.destroy()

    def request_exit():
        if not ask_password("Введите пароль, чтобы закрыть программу"):
            return
        if worker["t"] and worker["t"].is_alive():
            if not messagebox.askyesno("Идёт работа", "Копирование или архивация ещё идёт. Остановить и выйти?"):
                return
        quit_app()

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
        for key, (on, ext) in group_vars.items():
            cfg["skip_" + key] = on.get()
            cfg[key + "_ext"] = ext.get().strip()
        cfg["own_ext"] = own_var.get().strip()
        cfg["app_title"] = name_var.get().strip() or sb.APP_TITLE
        cfg["tray_tip"] = tip_var.get().strip()
        cfg["dest"] = sb.norm(dest_var.get())
        try:
            cfg["keep_days"] = max(1, int(days_var.get()))
        except ValueError:
            raise ValueError("Число дней хранения должно быть целым числом.")
        cfg["copy_schedule"] = copy_sched.get()
        cfg["copy_days"] = copy_days()
        cfg["copy_time"] = parse_time(copy_time, "копирования")
        prefix = prefix_var.get().strip()
        if any(ch in sb.BAD_NAME_CHARS for ch in prefix):
            raise ValueError("В названии копии нельзя использовать символы %s" % " ".join(sb.BAD_NAME_CHARS))
        cfg["name_prefix"] = prefix
        cfg["source_subfolder"] = sub_var.get()
        cfg["resume_on_logon"] = res_var.get()
        cfg["log_dir"] = sb.norm(logdir_var.get())
        try:
            cfg["log_keep_days"] = max(1, int(logdays_var.get()))
        except ValueError:
            raise ValueError("Число дней хранения журналов должно быть целым числом.")
        cfg["archive_enabled"] = arch_on.get()
        cfg["archive_mode"] = mode_var.get()
        cfg["archive_incomplete"] = inc_on.get()
        cfg["archive_weekday"] = sb.DAYS_FULL.index(wd_var.get())
        if date_var.get() in date_map:
            cfg["archive_date"] = date_map[date_var.get()]
        cfg["archive_schedule"] = arch_sched.get()
        cfg["archive_days"] = arch_days()
        cfg["archive_time"] = parse_time(arch_time, "архивации")
        cfg["archive_dest"] = sb.norm(arch_dest.get())
        cfg["archive_layout"] = layout_key()
        cfg["password_enabled"] = pw_on.get()
        cfg["background"] = bg_on.get()
        cfg["autostart"] = auto_on.get()
        if cfg["background"] or cfg["autostart"]:  # фон и автозапуск работают через трей
            tray_on.set(True)
        cfg["tray_enabled"] = tray_on.get()
        if cfg["archive_enabled"] and not sb.find_7z(cfg):
            if messagebox.askyesno("7-Zip", "7-Zip не найден. Указать путь к 7z.exe?"):
                p = filedialog.askopenfilename(title="Где 7z.exe?", filetypes=[("7z.exe", "7z.exe")])
                if p:
                    cfg["sevenzip"] = sb.norm(p)
            refresh_7z()
        sb.save_config(cfg)

    def save():
        turning_off = (cfg["password_enabled"] and not pw_on.get()) or (cfg["autostart"] and not auto_on.get())
        if turning_off and not ask_password("Введите пароль, чтобы выключить пароль или автозапуск", force=True):
            pw_on.set(cfg["password_enabled"])
            auto_on.set(cfg["autostart"])
            return
        try:
            collect()
        except ValueError as e:
            messagebox.showerror("Ошибка", str(e))
            return
        problems = sb.check_copy_config(cfg) + (sb.check_archive_config(cfg) if cfg["archive_enabled"] else [])
        ok, out = sb.apply_schedule(cfg)
        sb.save_config(cfg)
        apply_names()
        if not sb.set_autostart(cfg["autostart"]):
            msg_auto = "\n\nНе удалось настроить запуск вместе с Windows."
        else:
            msg_auto = ""
        if tray_wanted():
            start_tray()
        else:
            stop_tray()
        msg = "Копирование: %s.\nАрхивация: %s." % (
            sb.schedule_text(cfg["copy_schedule"], cfg["copy_days"], cfg["copy_time"]),
            sb.schedule_text(cfg["archive_schedule"], cfg["archive_days"], cfg["archive_time"])
            if cfg["archive_enabled"] else "выключена")
        if not ok:
            msg += "\n\nНе удалось настроить Планировщик заданий:\n" + out
        msg += msg_auto
        if problems:
            msg += "\n\nНужно исправить:\n• " + "\n• ".join(problems)
        (messagebox.showinfo if ok else messagebox.showerror)("Сохранено", "Настройки сохранены.\n\n" + msg)

    def start(job, checker):
        if worker["t"] and worker["t"].is_alive():
            return
        if not ask_password("Введите пароль, чтобы запустить вручную"):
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
        snapshot = json.loads(json.dumps(cfg))
        if job is sb.run_archive and not snapshot.get("archive_incomplete"):
            st = sb.load_state()
            date, _ = sb.choose_copy(snapshot, st)
            if not date:
                bad, _ = sb.choose_copy(dict(snapshot, archive_incomplete=True), st)
                if bad:
                    n = st["copies"].get(bad, {}).get("failed_count")
                    if not messagebox.askyesno(
                            "Неполная копия", "Копия за %s неполная%s.\nВсё равно архивировать?" % (
                                sb.fmt_date(bad), " (не скопировано файлов: %d)" % n if n else ""), icon="warning"):
                        return
                    snapshot["archive_incomplete"] = True  # только на этот раз
        stop.clear()
        log_txt.configure(state="normal")
        log_txt.delete("1.0", "end")
        log_txt.configure(state="disabled")
        for b in (copy_btn, arch_btn):
            b.configure(state="disabled")
        stop_btn.configure(state="normal")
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
                elif kind == "tray":
                    if dlg["open"]:
                        continue  # уже открыто окно ввода пароля
                    if val == "open":
                        show_window()
                    elif val == "copy":
                        start(sb.run_copy, sb.check_copy_config)
                    elif val == "archive":
                        start(sb.run_archive, sb.check_archive_config)
                    elif val == "exit":
                        request_exit()
                elif kind == "sched":
                    ok, out, exe = val
                    if ok:
                        cfg["task_exe"] = exe
                        sb.save_config(cfg)
                        msg = "Задачи в Планировщике переключены на эту версию программы:\n%s" % exe
                    else:
                        msg = "Не удалось обновить задачи в Планировщике. Нажмите «Сохранить».\n" + out
                    log_txt.configure(state="normal")
                    log_txt.insert("end", msg + "\n")
                    log_txt.configure(state="disabled")
                else:
                    for b in (copy_btn, arch_btn):
                        b.configure(state="normal")
                    stop_btn.configure(state="disabled")
                    refresh_status()
        except queue.Empty:
            pass
        root.after(200, poll)

    def clear_logs():
        if not ask_password("Введите пароль, чтобы удалить журналы"):
            return
        tmp_cfg = dict(cfg, dest=sb.norm(dest_var.get()), log_dir=sb.norm(logdir_var.get()))
        folder = sb.log_dir(tmp_cfg)
        if not messagebox.askyesno("Очистить журналы", "Удалить все журналы программы в папке\n%s?\n\n"
                                   "Другие файлы в этой папке не удаляются." % folder, icon="warning"):
            return

        def work():
            lock = sb.try_lock()
            if not lock:
                msgs.put(("log", "Идёт копирование или архивация: журналы удалю, когда они закончатся."))
                while not lock:
                    time.sleep(5)
                    lock = sb.try_lock()
            try:
                n = sb.cleanup_logs(tmp_cfg, everything=True)
                msgs.put(("log", "Журналы удалены: %d файлов." % n))
            finally:
                sb.release_lock(lock)
        threading.Thread(target=work, daemon=True).start()

    def open_logs():
        p = sb.log_dir(dict(cfg, dest=sb.norm(dest_var.get()), log_dir=sb.norm(logdir_var.get())))
        if p and os.path.isdir(p) and os.name == "nt":
            os.startfile(p)
        else:
            messagebox.showinfo("Журналы", "Журналов пока нет. Они появятся в папке:\n%s" % (p or "logs внутри «Бэкап в»"))

    # колесо мыши: над списком папок крутится список, а не всё окно
    def scroll(canvas, e):
        if canvas is None or canvas.yview() == (0.0, 1.0):
            return
        num = getattr(e, "num", 0)
        if num == 4:
            n = -30
        elif num == 5:
            n = 30
        elif sys.platform.startswith("win"):
            n = -int(e.delta / 6)
        else:
            n = -e.delta
        canvas.yview("scroll", n, "units")

    def under(e, box):
        w = root.winfo_containing(e.x_root, e.y_root)
        while w is not None:
            if w is box:
                return True
            w = getattr(w, "master", None)
        return False

    def global_wheel(e):
        try:
            if e.widget.winfo_class() == "Text":  # журнал крутится сам
                return
        except Exception:
            pass
        for box in (src_box, fold_box):
            if under(e, box):
                scroll(getattr(box, "_parent_canvas", None), e)
                return "break"
        scroll(getattr(body, "_parent_canvas", None), e)
        return "break"

    for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        root.bind_all(seq, global_wheel)  # заменяет обработчики customtkinter, которые крутили всё сразу

    def drop_focus(e):
        w = e.widget
        try:
            cls = w.winfo_class()
        except Exception:
            return
        if cls not in ("Entry", "Text", "TEntry", "TCombobox"):
            try:
                w.winfo_toplevel().focus_set()
            except Exception:
                pass
    root.bind_all("<Button-1>", drop_focus, add="+")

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
        if cfg["background"] and tray["icon"]:
            hide_to_tray()  # в фоне: крестик прячет окно в трей
        else:
            request_exit()

    def on_unmap(event):
        if event.widget is root and cfg["tray_enabled"] and tray["icon"] and root.state() == "iconic":
            root.after(50, hide_to_tray)  # «свернуть» прячет окно в трей

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.bind("<Unmap>", on_unmap)
    fill_sources()
    fill_excl()
    refresh_7z()
    refresh_status()

    # ---------- проверка установки и пароля
    if cfg["_status"] == "new":
        ok = install("Введите код установки и придумайте пароль. Без кода установки программа не откроется.")
    elif cfg["_status"] == "tampered":
        ok = install("Файл настроек изменён вне программы. Введите код установки и задайте пароль, "
                     "затем проверьте настройки и нажмите «Сохранить».")
    else:
        ok = tray_only or ask_password("Введите пароль, чтобы открыть программу")
    if not ok:
        sb.release_lock(gui_lock)
        root.destroy()
        return
    if sb.autostart_needs_update(cfg):  # новая версия exe: автозапуск указывает на неё
        sb.set_autostart(True)
    start_tray()
    if tray_only and not tray["icon"]:  # трей не получился: окно только по паролю
        if not ask_password("Введите пароль, чтобы открыть программу"):
            sb.release_lock(gui_lock)
            root.destroy()
            return
    if not tray_only or not tray["icon"]:
        root.deiconify()
    monitor()
    if sb.schedule_needs_update(cfg):  # запущена новая версия exe: перенастроить задачи на неё
        def update_tasks():
            c = json.loads(json.dumps(cfg))
            ok, out = sb.apply_schedule(c)
            msgs.put(("sched", (ok, out, c.get("task_exe", ""))))
        threading.Thread(target=update_tasks, daemon=True).start()
    poll()
    root.mainloop()


def _rgb(hex_color):
    if isinstance(hex_color, tuple):
        return hex_color
    if not hex_color:
        return None
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
