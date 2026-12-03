"""The journal: append-only, hash-linked, signed, and cut only by retention."""

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest

from neuromast.gateway.journal import GENESIS, Journal

from .rig import Wall

Make = Callable[..., Journal]


@pytest.fixture
def make(tmp_path: Path) -> Iterator[Make]:
    """Open journals on one file, and close them all after the test."""
    opened: list[Journal] = []

    def journal(key: bytes = b"key") -> Journal:
        opened.append(Journal(tmp_path / "j.db", key, Wall(1_000)))
        return opened[-1]

    yield journal
    for journal_ in opened:
        journal_.close()


def test_entries_link_to_the_last_and_verify(make: Make) -> None:
    journal = make()
    first = journal.append("fact", {"value": 0.31}, key="basil/moisture_index")
    second = journal.append("note", {"note": {"id": "occ:x"}})
    assert (first.rev, second.rev) == (1, 2)
    assert first.prev == GENESIS and second.prev == first.digest
    assert journal.verify()


def test_the_journal_file_is_private_to_its_owner(make: Make, tmp_path: Path) -> None:
    make().append("fact", {"value": 0.31})
    assert (tmp_path / "j.db").stat().st_mode & 0o777 == 0o600
    (tmp_path / "j.db").chmod(0o644)  # a file an older build left open to other accounts
    make()
    assert (tmp_path / "j.db").stat().st_mode & 0o777 == 0o600


def test_an_empty_key_signs_nothing(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="journal key is empty"):
        Journal(tmp_path / "j.db", b"", Wall(1_000))
    assert not (tmp_path / "j.db").exists()


def test_a_failed_commissioning_batch_rolls_back_all_entries(make: Make) -> None:
    journal = make()
    with pytest.raises(TypeError, match="not JSON serializable"):
        journal.append_many(
            [
                ("calibration", "soil_raw", {"cal": None}),
                ("fact", "basil/moisture_index", {"value": object()}),
            ]
        )
    assert journal.head() == 0
    assert journal.append("fact", {"value": 1}).prev == GENESIS
    assert journal.verify()


def test_nested_commissioning_batches_share_the_watch_transaction(make: Make) -> None:
    writer, reader = make(), make()
    with writer.transaction():
        first = writer.append("calibration", {"cal": "cal:scripted"})
        with pytest.raises(TypeError, match="not JSON serializable"):
            writer.append_many(
                [
                    ("calibration", "soil_raw", {"cal": None}),
                    ("fact", "soil_raw", {"value": object()}),
                ]
            )
        (pin,) = writer.append_many([("bookcase_dry_pin", "soil_raw", {"cal": "cal:scripted"})])
        assert reader.head() == 0
    assert reader.entries() == [first, pin]
    assert pin.prev == first.digest and reader.verify()


def test_an_update_or_delete_is_refused(make: Make, tmp_path: Path) -> None:
    make().append("fact", {"value": 1})
    with closing(sqlite3.connect(tmp_path / "j.db")) as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE journal SET body = '{}' WHERE rev = 1")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM journal WHERE rev = 1")


def test_a_tampered_entry_fails_verification(make: Make, tmp_path: Path) -> None:
    journal = make()
    journal.append("fact", {"value": 1})
    journal.append("fact", {"value": 2})
    with closing(sqlite3.connect(tmp_path / "j.db", isolation_level=None)) as db:
        db.execute("DROP TRIGGER journal_no_update")
        db.execute("""UPDATE journal SET body = '{"value": 9}' WHERE rev = 1""")
    assert not journal.verify()


def test_another_key_fails_verification(make: Make) -> None:
    make().append("fact", {"value": 1})
    assert not make(b"other").verify()


def test_retention_keeps_the_link_of_the_first_kept_entry(make: Make) -> None:
    journal = make()
    for n in range(5):
        journal.append("fact", {"value": n})
    journal.prune(4)
    assert journal.floor() == 4
    assert [e.rev for e in journal.entries()] == [4, 5]
    assert journal.verify()
    assert journal.append("fact", {"value": 5}).rev == 6


def test_entries_filter_by_kind_key_and_range(make: Make) -> None:
    journal = make()
    journal.append("fact", {"v": 1}, key="a")
    journal.append("note", {"v": 2}, key="a")
    journal.append("fact", {"v": 3}, key="b")
    assert [e.rev for e in journal.entries(kinds=("fact",))] == [1, 3]
    assert [e.rev for e in journal.entries(1, 2)] == [2]
    assert journal.last("fact", "a") is not None
    assert journal.count("fact") == 2 and journal.count("fact", "b") == 1


def test_a_closed_journal_refuses_appends(make: Make) -> None:
    journal = make()
    journal.close()
    with pytest.raises(sqlite3.ProgrammingError):
        journal.append("fact", {"value": 1})
