# Тесты логики бэкапа. На Windows используют настоящие robocopy и 7-Zip,
# на Linux/macOS — простые заменители из tests/fakes.
import datetime as dt
import json
import os
import shutil
import stat
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import simple_backup as sb  # noqa: E402

TODAY = dt.date.today().strftime("%Y-%m-%d")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    fakes = tmp_path / "fakes"
    if os.name != "nt":  # заменители robocopy и 7z (копируем, чтобы точно были исполняемыми)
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


def test_full_run(env):
    tmp, cfg = env
    (tmp / "BACKUPS" / "full_2000-01-01").mkdir(parents=True)
    (tmp / "BACKUPS" / "my_other_folder").mkdir()
    lines = []
    assert sb.run_backup(cfg, lines.append), "\n".join(lines)
    b = tmp / "BACKUPS" / ("full_" + TODAY) / "My Drive"
    assert (b / "HR" / "doc.txt").exists()
    assert (b / "IT" / "sub" / "secret" / "s.txt").exists()   # исключение только в HR
    assert not (b / "HR" / "sub" / "secret").exists()          # исключённая папка
    assert not (b / "HR" / "movie.mp4").exists()               # видео
    assert not (b / "Old").exists()                            # не отмечена
    assert any("новая папка «Old»" in l for l in lines)        # предупреждение о новой папке
    arch = tmp / "ARCH" / TODAY[:4] / ("full_" + TODAY) / "My Drive"
    assert sorted(os.listdir(arch)) == ["HR.7z", "IT.7z"]
    assert not (tmp / "BACKUPS" / "full_2000-01-01").exists()  # старый удалён
    assert (tmp / "BACKUPS" / "my_other_folder").exists()       # чужие папки не трогаем
    assert list((tmp / "BACKUPS" / "logs").glob("backup_*.log"))
    assert sb.load_state()["last_ok"] == TODAY


def test_failed_copy_keeps_old_backups(env):
    tmp, cfg = env
    cfg["sources"][0]["folders"].append("Missing")
    (tmp / "BACKUPS" / "full_2000-01-01").mkdir(parents=True)
    assert not sb.run_backup(cfg, lambda s: None)
    assert (tmp / "BACKUPS" / "full_2000-01-01").exists()
    assert not (tmp / "ARCH").exists()
    st = sb.load_state()
    assert st["last_result"] == "ОШИБКА" and st["last_ok"] == ""


def test_not_started_without_settings(env):
    tmp, cfg = env
    empty = json.loads(json.dumps(sb.DEFAULT_CONFIG))
    lines = []
    assert not sb.run_backup(empty, lines.append)
    assert any("источник" in l for l in lines)
    cfg["dest"] = os.path.join(cfg["sources"][0]["path"], "HR")
    assert any("внутри источника" in p for p in sb.check_config(cfg))


def test_cleanup_never_deletes_last_ok(env):
    tmp, cfg = env
    for d in ["full_2000-01-01", "full_2000-01-02"]:
        (tmp / "BACKUPS" / d).mkdir(parents=True)
    log = sb.Log(str(tmp / "logs"), "x", lambda s: None)
    assert sb.step_cleanup(cfg, log, "full_2000-01-02", dt.date.today())
    assert not (tmp / "BACKUPS" / "full_2000-01-01").exists()
    assert (tmp / "BACKUPS" / "full_2000-01-02").exists()


def test_source_names():
    assert sb.source_name("G:\\", []) == "Диск_G"
    assert sb.source_name(os.path.join("x", "Docs"), ["Docs"]) == "Docs_2"
