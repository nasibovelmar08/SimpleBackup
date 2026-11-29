# Тесты логики. На Windows используют настоящие robocopy и 7-Zip,
# на Linux/macOS — простые заменители из tests/fakes.
import datetime as dt
import json
import os
import shutil
import stat
import sys
import threading
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import simple_backup as sb  # noqa: E402

TODAY = dt.date.today().strftime("%Y-%m-%d")


def days_ago(n):
    return (dt.date.today() - dt.timedelta(days=n)).strftime("%Y-%m-%d")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setattr(sb, "LOCK_POLL", 0.2)
    fakes = tmp_path / "fakes"
    if os.name != "nt":  # заменители robocopy и 7z
        shutil.copytree(os.path.join(HERE, "fakes"), fakes)
        for f in fakes.iterdir():
            f.chmod(f.stat().st_mode | stat.S_IXUSR)
        monkeypatch.setenv("PATH", str(fakes) + os.pathsep + os.environ["PATH"])
    src = tmp_path / "Disk" / "My Drive"
    for f in ["HR", "IT", "Old"]:
        (src / f / "sub" / "secret").mkdir(parents=True)
        (src / f / "doc.txt").write_text("x")
        (src / f / "sub" / "secret" / "s.txt").write_text("s")
        (src / f / "movie.mp4").write_text("v")
    cfg = json.loads(json.dumps(sb.DEFAULT_CONFIG))
    cfg.update(
        sources=[{"path": str(src), "name": "My Drive", "folders": ["HR", "IT"], "known": ["HR", "IT"]}],
        exclude_dirs=[str(src / "HR" / "sub" / "secret")],
        dest=str(tmp_path / "BACKUPS"), keep_days=2,
        archive_enabled=True, archive_dest=str(tmp_path / "ARCH"),
    )
    if os.name != "nt":
        cfg["sevenzip"] = str(fakes / "7z")
    return tmp_path, cfg


def fake_copy(tmp, date, status="OK", archived=""):
    d = tmp / "BACKUPS" / ("full_" + date) / "My Drive" / "HR"
    d.mkdir(parents=True)
    (d / "a.txt").write_text(date)
    sb.update_state(lambda st: st["copies"].__setitem__(date, {"status": status, "archived": archived}))


def test_copy(env):
    tmp, cfg = env
    (tmp / "BACKUPS" / "full_2000-01-01").mkdir(parents=True)
    (tmp / "BACKUPS" / "my_other_folder").mkdir()
    cfg["source_subfolder"] = True
    lines = []
    assert sb.run_copy(cfg, lines.append), "\n".join(lines)
    assert any(sb.__version__ in l for l in lines)
    b = tmp / "BACKUPS" / ("full_" + TODAY) / "My Drive"
    assert (b / "HR" / "doc.txt").exists()
    assert (b / "IT" / "sub" / "secret" / "s.txt").exists()   # исключение только в HR
    assert not (b / "HR" / "sub" / "secret").exists()
    assert not (b / "HR" / "movie.mp4").exists()
    assert not (b / "Old").exists()                            # не отмечена
    assert any("новая папка «Old»" in l for l in lines)
    assert not (tmp / "BACKUPS" / "full_2000-01-01").exists()  # старая удалена
    assert (tmp / "BACKUPS" / "my_other_folder").exists()
    assert not (tmp / "ARCH").exists()                         # копирование не архивирует
    assert sb.load_state()["copies"][TODAY]["status"] == "OK"


def test_flat_layout_copy_and_archive(env):
    tmp, cfg = env
    assert cfg["source_subfolder"] is False                  # по умолчанию без папки источника
    lines = []
    assert sb.run_copy(cfg, lines.append), "\n".join(lines)
    b = tmp / "BACKUPS" / ("full_" + TODAY)
    assert (b / "HR" / "doc.txt").exists() and (b / "IT").exists()
    assert not (b / "My Drive").exists()
    assert sb.run_archive(cfg, lines.append), "\n".join(lines)
    out = tmp / "ARCH" / TODAY[:4] / ("full_" + TODAY)
    assert (out / "HR.7z").exists() and (out / sb.DONE_FILE).exists()


def test_layout_change_rebuilds_today(env):
    tmp, cfg = env
    cfg["source_subfolder"] = True
    assert sb.run_copy(cfg, lambda s: None)
    cfg["source_subfolder"] = False
    assert sb.run_copy(cfg, lambda s: None)
    b = tmp / "BACKUPS" / ("full_" + TODAY)
    assert (b / "HR").exists() and not (b / "My Drive").exists()


def test_copy_name_and_old_copies_cleaned(env):
    tmp, cfg = env
    fake_copy(tmp, days_ago(10))                              # старое название full_
    cfg["name_prefix"] = "Бэкап_"
    assert sb.copy_name(cfg, TODAY) == "Бэкап_" + TODAY
    assert sb.run_copy(cfg, lambda s: None)
    assert (tmp / "BACKUPS" / ("Бэкап_" + TODAY) / "HR").exists()
    assert not (tmp / "BACKUPS" / ("full_" + days_ago(10))).exists()
    assert sb.copies_on_disk(cfg) == [TODAY]
    assert sb.run_archive(cfg, lambda s: None)
    assert (tmp / "ARCH" / TODAY[:4] / ("Бэкап_" + TODAY) / "HR.7z").exists()


def test_name_and_duplicate_checks(env):
    tmp, cfg = env
    cfg["name_prefix"] = "a/b"
    assert sb.check_copy_config(cfg)
    cfg["name_prefix"] = "full_"
    other = tmp / "Disk2" / "Drive2"
    (other / "HR").mkdir(parents=True)
    cfg["sources"].append({"path": str(other), "name": "Drive2", "folders": ["HR"], "known": ["HR"]})
    assert any("HR" in e for e in sb.check_copy_config(cfg))  # две папки HR в одной копии
    cfg["source_subfolder"] = True
    assert not sb.check_copy_config(cfg)


def test_log_folder_option(env):
    tmp, cfg = env
    assert sb.log_dir(cfg) == os.path.join(cfg["dest"], "logs")
    cfg["log_dir"] = str(tmp / "MyLogs")
    assert sb.run_copy(cfg, lambda s: None)
    assert list((tmp / "MyLogs").iterdir())
    assert not (tmp / "BACKUPS" / "logs").exists()


def test_failed_copy_is_not_archived_and_keeps_old(env):
    tmp, cfg = env
    fake_copy(tmp, "2000-01-01")
    cfg["sources"][0]["folders"].append("Missing")
    assert not sb.run_copy(cfg, lambda s: None)
    assert (tmp / "BACKUPS" / "full_2000-01-01").exists()
    assert sb.load_state()["copies"][TODAY]["status"] == "ОШИБКА"
    lines = []
    assert sb.run_archive(cfg, lines.append)                   # архивирует последнюю УДАЧНУЮ
    assert any("01.01.2000" in l for l in lines)
    assert (tmp / "ARCH" / "2000" / "full_2000-01-01" / "My Drive" / "HR.7z").exists()


def test_archive_latest(env):
    tmp, cfg = env
    fake_copy(tmp, days_ago(2))
    fake_copy(tmp, days_ago(1))
    lines = []
    assert sb.run_archive(cfg, lines.append), "\n".join(lines)
    d = days_ago(1)
    out = tmp / "ARCH" / d[:4] / ("full_" + d)
    assert (out / "My Drive" / "HR.7z").exists()
    assert (out / sb.DONE_FILE).exists()
    assert not list(out.rglob("*.tmp"))
    assert sb.load_state()["copies"][d]["archived"]
    # по расписанию та же копия второй раз не архивируется
    lines = []
    assert sb.run_archive(cfg, lines.append, manual=False)
    assert any("уже заархивирована" in l for l in lines)


def test_archive_weekday_and_date(env):
    tmp, cfg = env
    for n in range(1, 9):
        fake_copy(tmp, days_ago(n))
    target = dt.date.today() - dt.timedelta(days=3)
    cfg.update(archive_mode="weekday", archive_weekday=target.weekday())
    st = sb.load_state()
    assert sb.choose_copy(cfg, st)[0] == days_ago(3)
    cfg.update(archive_mode="date", archive_date=days_ago(6))
    assert sb.choose_copy(cfg, st)[0] == days_ago(6)
    cfg.update(archive_date="1999-01-01")
    lines = []
    assert not sb.run_archive(cfg, lines.append)
    assert any("ПРОПУСК" in l for l in lines)


def test_incomplete_copy_never_chosen(env):
    tmp, cfg = env
    fake_copy(tmp, days_ago(2))
    fake_copy(tmp, days_ago(1), status="ОШИБКА")
    assert sb.choose_copy(cfg, sb.load_state())[0] == days_ago(2)
    cfg.update(archive_mode="date", archive_date=days_ago(1))
    assert sb.choose_copy(cfg, sb.load_state())[0] is None


def test_bad_archive_not_sent(env, monkeypatch):
    tmp, cfg = env
    fake_copy(tmp, days_ago(1))
    real = sb.run_cmd
    monkeypatch.setattr(sb, "run_cmd", lambda a, s: 2 if a[1] == "t" else real(a, s))  # проверка не прошла
    assert not sb.run_archive(cfg, lambda s: None)
    out = tmp / "ARCH" / days_ago(1)[:4] / ("full_" + days_ago(1))
    assert not list(out.rglob("*.7z")) and not list(out.rglob("*.tmp"))
    assert not (out / sb.DONE_FILE).exists()


def test_cleanup_keeps_copy_waiting_for_archive(env):
    tmp, cfg = env
    for n in (10, 9, 1):
        fake_copy(tmp, days_ago(n))
    target = dt.date.today() - dt.timedelta(days=9)
    cfg.update(archive_mode="weekday", archive_weekday=target.weekday())
    assert sb.cleanup(cfg, sb.Log(str(tmp / "logs"), "t", lambda s: None), dt.date.today())
    assert not (tmp / "BACKUPS" / ("full_" + days_ago(10))).exists()
    assert (tmp / "BACKUPS" / ("full_" + days_ago(9))).exists()   # ждёт архивации
    assert (tmp / "BACKUPS" / ("full_" + days_ago(1))).exists()   # последняя удачная


def test_archive_waits_for_copy(env):
    tmp, cfg = env
    fake_copy(tmp, days_ago(1))
    lock = sb.try_lock()                                   # «идёт копирование»
    assert lock
    lines, res = [], {}
    t = threading.Thread(target=lambda: res.setdefault("ok", sb.run_archive(cfg, lines.append)))
    t.start()
    time.sleep(1)
    assert t.is_alive() and any("Жду" in l for l in lines)
    sb.release_lock(lock)
    t.join(20)
    assert res.get("ok") is True


def test_not_started_without_settings(env):
    empty = json.loads(json.dumps(sb.DEFAULT_CONFIG))
    lines = []
    assert not sb.run_copy(empty, lines.append)
    assert any("источник" in l for l in lines)
    assert not sb.run_archive(empty, lambda s: None)


def test_schedule_script():
    cfg = dict(sb.DEFAULT_CONFIG, copy_schedule=True, copy_days=[0, 2, 4], archive_enabled=True,
               archive_schedule=True, archive_days=[5], archive_time="05:30")
    s = sb.ps_register(sb.TASK_COPY, "--copy", cfg["copy_days"], cfg["copy_time"])
    assert "Monday,Wednesday,Friday" in s and "--copy" in s


def test_source_names():
    assert sb.source_name("G:\\", []) == "Диск_G"
    assert sb.source_name(os.path.join("x", "Docs"), ["Docs"]) == "Docs_2"


def test_version_format():
    parts = sb.__version__.split(".")
    assert len(parts) == 3 and all(p.isdigit() for p in parts)


def test_icon_and_glyphs():
    pytest.importorskip("PIL")
    import art
    assert art.app_icon(64).size == (64, 64)
    for name in ["folder", "block", "drive", "box", "send", "play", "stop", "save", "log", "plus", "minus",
                 "clock", "refresh", "check"]:
        assert art.glyph(name, 20).size == (20, 20)


def test_ui_module_imports():
    pytest.importorskip("customtkinter")
    import ui
    assert "light" in ui.THEMES


def test_schedule_follows_new_exe(monkeypatch):
    cfg = json.loads(json.dumps(sb.DEFAULT_CONFIG))
    assert not sb.schedule_needs_update(cfg)               # расписание выключено
    cfg["copy_schedule"] = True
    monkeypatch.setattr(sb, "self_command", lambda flag: ("C:\\Apps\\SimpleBackup-1.0.3.exe", flag))
    cfg["task_exe"] = "C:\\Apps\\SimpleBackup-1.0.2.exe"
    assert sb.schedule_needs_update(cfg)                   # запущен новый exe
    cfg["task_exe"] = "C:\\Apps\\SimpleBackup-1.0.3.exe"
    assert not sb.schedule_needs_update(cfg)


def test_install_code_and_passwords():
    import security
    assert not security.check_install_code("AAAA-BBBB-CCCC-DDDD")
    stored = security.make_secret("мой пароль")
    assert security.check_secret("мой пароль", stored) and not security.check_secret("другой", stored)
    assert "мой пароль" not in json.dumps(stored, ensure_ascii=False)
    code = security.new_recovery_code()
    rec = security.make_secret(code)
    assert security.check_recovery(code.lower().replace("-", " "), rec)   # регистр и дефисы не важны


def test_settings_protection(env):
    import security
    cfg = json.loads(json.dumps(sb.DEFAULT_CONFIG))
    assert sb.load_config()["_status"] == "new"              # не установлена
    cfg["machine"] = security.machine_id()
    cfg["password"] = security.make_secret("1234")
    sb.save_config(cfg)
    assert sb.load_config()["_status"] == "ok"
    with open(sb.config_file(), encoding="utf-8") as f:      # правка вручную
        raw = json.load(f)
    raw["dest"] = "C:\\\\Other"
    sb.save_json(sb.config_file(), raw)
    assert sb.load_config()["_status"] == "tampered"
    raw["machine"] = "другой компьютер"                      # настройки с чужого компьютера
    sb.save_json(sb.config_file(), raw)
    assert sb.load_config()["_status"] == "new"


def test_scheduled_run_refuses_tampered_settings(env, monkeypatch):
    tmp, cfg = env
    sb.save_json(sb.config_file(), dict(cfg, machine="x"))   # не подписано на этом компьютере
    monkeypatch.setattr(sys, "argv", ["simple_backup.py", "--copy"])
    with pytest.raises(SystemExit) as e:
        sb.main()
    assert e.value.code == 2
    assert not (tmp / "BACKUPS" / ("full_" + TODAY)).exists()


def test_tray_icon_colors():
    pytest.importorskip("PIL")
    import art
    for st in ("ok", "busy", "error"):
        assert art.tray_icon(st, 32).size == (32, 32)


def test_exclude_groups_and_own_ext(env):
    tmp, cfg = env
    src = tmp / "Disk" / "My Drive" / "HR"
    for n in ("song.mp3", "voice.wav", "img.iso", "Thumbs.db", "~lock.docx", "pic.psd", "keep.docx"):
        (src / n).write_text("x")
    assert sb.ext_patterns("mp3, .wav *.ogg thumbs.db ~* mp3") == ["*.mp3", "*.wav", "*.ogg", "thumbs.db", "~*"]
    cfg.update(skip_audio=False, skip_temp=True, temp_ext="~* Thumbs.db", own_ext="mp3 psd")
    pats = sb.exclude_patterns(cfg)
    assert "*.mp4" in pats and "*.mp3" in pats and "*.wav" not in pats and "*.iso" not in pats
    assert sb.run_copy(cfg, lambda s: None)
    b = tmp / "BACKUPS" / ("full_" + TODAY) / "HR"
    assert (b / "keep.docx").exists() and (b / "voice.wav").exists() and (b / "img.iso").exists()
    for n in ("song.mp3", "pic.psd", "Thumbs.db", "~lock.docx", "movie.mp4"):
        assert not (b / n).exists(), n


def test_errors_go_to_separate_file(env):
    tmp, cfg = env
    cfg["sources"][0]["folders"].append("Missing")
    assert not sb.run_copy(cfg, lambda s: None)
    errs = (tmp / "BACKUPS" / "logs" / sb.ERRORS_FILE).read_text(encoding="utf-8-sig")
    assert "Копирование" in errs and "Missing" in errs and "ОШИБКА" in errs
    assert "OK" not in errs.split("ОШИБКА")[0]                # обычные строки туда не пишутся


def test_app_title_defaults():
    assert sb.DEFAULT_CONFIG["app_title"] == sb.APP_TITLE
    assert sb.DEFAULT_CONFIG["tray_tip"] == ""
    assert sb.DEFAULT_CONFIG["skip_video"] is True
    on = {k for k, _, _ in sb.EXCLUDE_GROUPS if sb.DEFAULT_CONFIG["skip_" + k]}
    assert on == {"video", "gdrive"}


def test_google_drive_shortcuts_skipped_by_default(env):
    tmp, cfg = env
    src = tmp / "Disk" / "My Drive" / "HR"
    (src / "plan.gsheet").write_text("{}")
    (src / "memo.gdoc").write_text("{}")
    assert sb.run_copy(cfg, lambda s: None)
    b = tmp / "BACKUPS" / ("full_" + TODAY) / "HR"
    assert (b / "doc.txt").exists()
    assert not (b / "plan.gsheet").exists() and not (b / "memo.gdoc").exists()


ROBO_ERR = (
    "\r\n  Started : 28 Nov\r\n"
    "2026/11/28 23:14:30 ERROR 1 (0x00000001) Copying File G:\\My Drive\\HR\\a.gsheet\r\nIncorrect function.\r\n"
    "Waiting 5 seconds... Retrying...\r\n"
    "2026/11/28 23:14:35 ERROR 1 (0x00000001) Copying File G:\\My Drive\\HR\\a.gsheet\r\nIncorrect function.\r\n"
    "2026/11/28 23:15:00 ОШИБКА 32 (0x00000020) Копирование файла G:\\My Drive\\HR\\Отчёт.xlsx\r\n"
    "Процесс не может получить доступ к файлу.\r\n")


def test_robocopy_errors_parsed(tmp_path, monkeypatch):
    monkeypatch.setattr(sb, "_oem_codec", lambda: "cp866")  # как на русской Windows (у сборщика GitHub она английская)
    old = "2026/11/27 10:00:00 ERROR 5 (0x00000005) Copying File G:\\old.txt\r\nAccess is denied.\r\n"
    for enc in ("utf-16-le", "cp866"):
        f = tmp_path / ("r_" + enc + ".log")
        head = (b"\xff\xfe" if enc == "utf-16-le" else b"") + old.encode(enc)
        f.write_bytes(head + ROBO_ERR.encode(enc))
        errs = sb.robocopy_errors(str(f), len(head))        # только новая часть журнала
        assert errs == [("G:\\My Drive\\HR\\a.gsheet", "Incorrect function. (код 1)"),
                        ("G:\\My Drive\\HR\\Отчёт.xlsx", "Процесс не может получить доступ к файлу. (код 32)")], enc
        assert len(sb.robocopy_errors(str(f))) == 3


def test_failed_files_listed_in_error_log(env, monkeypatch):
    tmp, cfg = env
    real = sb.run_cmd

    def fake(args, stop):
        if args[0] == "robocopy" and args[1].endswith("HR"):
            log = [a for a in args if a.startswith("/UNILOG+:")][0][9:]
            with open(log, "ab") as f:
                f.write(ROBO_ERR.encode("utf-16-le"))
            return 9
        return real(args, stop)
    monkeypatch.setattr(sb, "run_cmd", fake)
    assert not sb.run_copy(cfg, lambda s: None)
    errs = (tmp / "BACKUPS" / "logs" / sb.ERRORS_FILE).read_text(encoding="utf-8-sig")
    assert "a.gsheet" in errs and "Incorrect function" in errs and "Отчёт.xlsx" in errs
    assert errs.count("a.gsheet") == 1


def test_archive_incomplete_when_allowed(env):
    tmp, cfg = env
    fake_copy(tmp, days_ago(2))
    fake_copy(tmp, days_ago(1), status="ОШИБКА")
    sb.update_state(lambda st: st["copies"][days_ago(1)].update(
        failed_count=2, failed=[["G:\\My Drive\\HR\\a.gsheet", "Incorrect function. (код 1)"]]))
    assert sb.choose_copy(cfg, sb.load_state())[0] == days_ago(2)       # по умолчанию только удачные
    cfg["archive_incomplete"] = True
    assert sb.choose_copy(cfg, sb.load_state())[0] == days_ago(1)
    cfg.update(archive_mode="date", archive_date=days_ago(1))
    assert sb.choose_copy(cfg, sb.load_state())[0] == days_ago(1)
    assert sb.run_archive(cfg, lambda s: None)
    d = days_ago(1)
    out = tmp / "ARCH" / d[:4] / ("full_" + d)
    assert (out / "My Drive" / "HR.7z").exists()
    done = (out / sb.DONE_FILE).read_text(encoding="utf-8-sig")
    assert "неполной" in done and "a.gsheet" in done and "и ещё 1" in done
    errs = (tmp / "BACKUPS" / "logs" / sb.ERRORS_FILE).read_text(encoding="utf-8-sig")
    assert "неполная копия" in errs


def test_failed_copy_remembers_failed_files(env):
    tmp, cfg = env
    cfg["sources"][0]["folders"].append("Missing")
    assert not sb.run_copy(cfg, lambda s: None)
    info = sb.load_state()["copies"][TODAY]
    assert info["failed_count"] == 1 and "Missing" in info["failed"][0][0]


def test_all_failed_files_in_error_log(env, monkeypatch):
    tmp, cfg = env
    real = sb.run_cmd
    many = "".join("2026/11/28 23:14:30 ERROR 1 (0x00000001) Copying File G:\\My Drive\\HR\\f%02d.gdoc\r\n"
                   "Incorrect function.\r\n" % i for i in range(25))

    def fake(args, stop):
        if args[0] == "robocopy" and args[1].endswith("HR"):
            log = [a for a in args if a.startswith("/UNILOG+:")][0][9:]
            with open(log, "ab") as f:
                f.write(many.encode("utf-16-le"))
            return 9
        return real(args, stop)
    monkeypatch.setattr(sb, "run_cmd", fake)
    lines = []
    assert not sb.run_copy(cfg, lines.append)
    shown = [l for l in lines if "ОШИБКА файла" in l]
    assert len(shown) == sb.ERRORS_SHOWN and any("и ещё 5" in l for l in lines)
    errs = (tmp / "BACKUPS" / "logs" / sb.ERRORS_FILE).read_text(encoding="utf-8-sig")
    assert all("f%02d.gdoc" % i in errs for i in range(25))
    assert sb.load_state()["copies"][TODAY]["failed_count"] == 25


def test_cleanup_logs(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    old, new = days_ago(40), days_ago(1)
    for n in ("copy_%s_02-00.log" % old, "robocopy_%s_02-00.log" % old, "archive_%s_05-00.log" % new,
              "copy_%s_02-00.log" % new, "my_notes.txt"):
        (logs / n).write_text("x")
    od = dt.datetime.strptime(old, "%Y-%m-%d").strftime("%d.%m.%Y")
    nd = dt.datetime.strptime(new, "%Y-%m-%d").strftime("%d.%m.%Y")
    (logs / sb.ERRORS_FILE).write_text("[%s 01:00:00] старая\n[%s 01:00:00] новая\n" % (od, nd), encoding="utf-8-sig")
    cfg = dict(sb.DEFAULT_CONFIG, log_dir=str(logs), log_keep_days=30)
    assert sb.cleanup_logs(cfg) == 2
    names = sorted(p.name for p in logs.iterdir())
    assert "copy_%s_02-00.log" % new in names and "my_notes.txt" in names
    assert "copy_%s_02-00.log" % old not in names
    errs = (logs / sb.ERRORS_FILE).read_text(encoding="utf-8-sig")
    assert "новая" in errs and "старая" not in errs
    keep = str(logs / ("copy_%s_02-00.log" % new))
    assert sb.cleanup_logs(cfg, everything=True, keep=(keep,)) == 2  # archive_ и ошибки.log
    assert sorted(p.name for p in logs.iterdir()) == sorted(["copy_%s_02-00.log" % new, "my_notes.txt"])


def test_archive_layouts(env):
    tmp, cfg = env
    arch = tmp / "ARCH"
    c = dict(cfg, archive_layout="year")
    assert sb.archive_target(c, "2026-11-28", "full_2026-11-28") == str(arch / "2026" / "full_2026-11-28")
    c["archive_layout"] = "flat"
    assert sb.archive_target(c, "2026-11-28", "full_2026-11-28") == str(arch / "full_2026-11-28")
    c["archive_layout"] = "month"
    assert sb.archive_target(c, "2026-01-05", "x") == str(arch / "2026" / "01. Yanvar" / "x")
    (arch / "2026" / "11. Noyabr_old").mkdir(parents=True)  # своя папка месяца, другое название
    (arch / "2026" / "1. Yanvar").mkdir()
    (arch / "2026" / "10. Oktyabr").mkdir()
    assert sb.archive_target(c, "2026-11-28", "x") == str(arch / "2026" / "11. Noyabr_old" / "x")
    assert sb.archive_target(c, "2026-01-05", "x") == str(arch / "2026" / "1. Yanvar" / "x")
    assert sb.archive_target(c, "2026-10-05", "x") == str(arch / "2026" / "10. Oktyabr" / "x")


def test_archive_by_month(env):
    tmp, cfg = env
    d = days_ago(1)
    fake_copy(tmp, d)
    cfg["archive_layout"] = "month"
    assert sb.run_archive(cfg, lambda s: None)
    month = "%s. %s" % (d[5:7], sb.MONTHS[int(d[5:7]) - 1])
    out = tmp / "ARCH" / d[:4] / month / ("full_" + d)
    assert (out / "My Drive" / "HR.7z").exists() and (out / sb.DONE_FILE).exists()


def test_last_scheduled():
    now = dt.datetime(2026, 11, 29, 10, 0)                  # воскресенье
    assert sb.last_scheduled([6], "02:00", now) == dt.datetime(2026, 11, 29, 2, 0)
    assert sb.last_scheduled([6], "12:00", now) == dt.datetime(2026, 11, 22, 12, 0)
    assert sb.last_scheduled([4], "02:00", now) == dt.datetime(2026, 11, 27, 2, 0)
    assert sb.last_scheduled([], "02:00", now) is None


def test_resume_interrupted_copy_same_folder(env):
    tmp, cfg = env
    d = days_ago(1)
    old = tmp / "BACKUPS" / ("full_" + d)
    (old / "HR").mkdir(parents=True)
    (old / "HR" / "doc.txt").write_text("x")
    sb.update_state(lambda st: st["copies"].__setitem__(d, {"status": "ВЫПОЛНЯЕТСЯ", "archived": "",
                                                           "dir": "full_" + d, "layout": "flat"}))
    cfg["archive_enabled"] = False
    lines = []
    assert sb.run_resume(cfg, lines.append, delay=0)
    assert any("была прервана" in l for l in lines)
    assert (old / "IT" / "doc.txt").exists()                # докопировано в ту же папку
    assert not (tmp / "BACKUPS" / ("full_" + TODAY)).exists()
    assert sb.load_state()["copies"][d]["status"] == "OK"
    assert "Докопирую" in sb.load_state()["notice"]
    lines = []
    assert sb.run_resume(cfg, lines.append, delay=0)        # второй раз делать нечего
    assert not lines


def test_resume_missed_schedule_and_archive(env):
    tmp, cfg = env
    now = dt.datetime.now()
    cfg.update(copy_schedule=True, copy_days=list(range(7)), copy_time="00:00",
               archive_schedule=True, archive_days=list(range(7)), archive_time="00:00")
    plan = sb.resume_plan(cfg, sb.load_state(), now)
    assert plan[1] and plan[2]                               # копии и архива ещё не было
    assert sb.run_resume(cfg, lambda s: None, delay=0)
    assert (tmp / "BACKUPS" / ("full_" + TODAY) / "HR").exists()
    assert (tmp / "ARCH" / TODAY[:4] / ("full_" + TODAY) / sb.DONE_FILE).exists()
    assert sb.resume_plan(cfg, sb.load_state(), dt.datetime.now())[1:3] == (False, False)


def test_resume_interrupted_archive(env):
    tmp, cfg = env
    fake_copy(tmp, days_ago(1))
    sb.update_state(lambda st: st.__setitem__("archive_running", days_ago(1)))
    plan = sb.resume_plan(cfg, sb.load_state(), dt.datetime.now())
    assert plan[2] and not plan[1]
    assert sb.run_resume(cfg, lambda s: None, delay=0)
    assert "archive_running" not in sb.load_state()
    assert (tmp / "ARCH" / days_ago(1)[:4] / ("full_" + days_ago(1)) / sb.DONE_FILE).exists()


def test_resume_off_and_task_script(env, monkeypatch):
    tmp, cfg = env
    sb.update_state(lambda st: st.__setitem__("archive_running", days_ago(1)))
    cfg["resume_on_logon"] = False
    assert sb.run_resume(cfg, lambda s: None, delay=0)
    assert sb.load_state().get("archive_running")           # ничего не делали
    s = sb.ps_register_logon(sb.TASK_RESUME, "--resume")
    assert "-AtLogOn" in s and "--resume" in s and sb.TASK_RESUME in s
    assert sb.resume_wanted(dict(cfg, resume_on_logon=True))
