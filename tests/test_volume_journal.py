"""Unit tests for the crash-safe volume journal."""

from src.volume_journal import VolumeJournal, plan_recovery, split_session_key


def test_save_load_clear_roundtrip(tmp_path):
    path = tmp_path / "state" / "ducked.json"
    journal = VolumeJournal(str(path))

    journal.save({"Speakers:100:spotify.exe": 0.8})
    assert path.exists()
    assert VolumeJournal(str(path)).load() == {"Speakers:100:spotify.exe": 0.8}

    journal.clear()
    assert not path.exists()
    assert journal.load() == {}


def test_save_skips_unchanged_writes(tmp_path):
    path = tmp_path / "ducked.json"
    journal = VolumeJournal(str(path))
    journal.save({"a:1:x.exe": 0.5})
    path.unlink()  # if save() wrote again, the file would come back
    journal.save({"a:1:x.exe": 0.5})
    assert not path.exists()


def test_corrupt_journal_is_ignored(tmp_path):
    path = tmp_path / "ducked.json"
    path.write_text("{not json")
    assert VolumeJournal(str(path)).load() == {}


def test_disabled_journal_is_a_no_op():
    journal = VolumeJournal(None)
    journal.save({"a:1:x.exe": 0.5})
    assert journal.load() == {}
    journal.clear()


def test_split_session_key_handles_colons_in_device_name():
    assert split_session_key("Headphones (BT: Sony):42:chrome.exe") == ("Headphones (BT: Sony)", "42", "chrome.exe")


def test_plan_recovery_matches_exact_key_and_restarted_app():
    journal = {
        "Speakers:100:spotify.exe": 0.9,
        "Speakers:200:chrome.exe": 1.0,
        "Speakers:300:vlc.exe": 0.6,
    }
    current = {
        "Speakers:100:spotify.exe": 0.18,  # same PID, still ducked -> restore
        "Speakers:999:Chrome.exe": 0.2,    # restarted with new PID -> restore by name
        "Speakers:300:vlc.exe": 0.6,       # already back to normal -> leave alone
        "Speakers:400:game.exe": 0.3,      # never ducked by us -> leave alone
    }
    assert plan_recovery(journal, current) == {
        "Speakers:100:spotify.exe": 0.9,
        "Speakers:999:Chrome.exe": 1.0,
    }
