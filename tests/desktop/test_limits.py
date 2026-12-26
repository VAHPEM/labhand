"""Without GNOME and without a real control group: what counts as free memory in a made-up group folder."""
import pytest

from labhand.desktop import limits


@pytest.fixture
def group(monkeypatch, tmp_path):
    """Writes a group of 300 MB with 290 MB in use, made of the given lines of memory.stat (in MB)."""
    def write(**mb):
        (tmp_path / "memory.max").write_text(f"{300 * 2**20}\n")
        (tmp_path / "memory.current").write_text(f"{290 * 2**20}\n")
        (tmp_path / "memory.stat").write_text("".join(f"{key} {value * 2**20}\n" for key, value in mb.items()))
        return tmp_path

    monkeypatch.setattr(limits, "_groups", lambda: [str(tmp_path)])
    monkeypatch.setenv("LABHAND_DESKTOP_MIN_MEMORY_MB", "100")
    monkeypatch.setenv("LABHAND_DESKTOP_MIN_PROCESSES", "0")
    return write


def test_reclaimable_cache_is_free(group):
    group(anon=40, file=240, shmem=50, active_file=70, inactive_file=120, slab_reclaimable=10)
    assert limits.free_memory_mb() == 210              # shared memory stays counted as used
    assert limits.shortage() is None
    group(inactive_file=400)                           # the two files are not read at the same moment
    assert limits.free_memory_mb() == 300


def test_a_full_group_is_refused(group):
    group(anon=230, file=60, shmem=60, active_file=0, inactive_file=0, slab_reclaimable=0)
    assert limits.free_memory_mb() == 10
    assert limits.shortage() == "memory is short: 10 MB free, 100 MB wanted"
    folder = group()
    for text in ("broken\n", None):                    # no readable memory.stat: nothing is taken for free
        (folder / "memory.stat").write_text(text) if text else (folder / "memory.stat").unlink()
        assert "10 MB free" in limits.shortage()
