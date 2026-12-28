from types import SimpleNamespace

import pytest

from mcp_zimbra import common


def find(*names, delim="/", flags=None):
    folders = [
        SimpleNamespace(name=name, delim=delim, flags=(flags or {}).get(name, ()))
        for name in names
    ]
    mailbox = SimpleNamespace(folder=SimpleNamespace(list=lambda: folders))
    return common._find_folder(mailbox, "\\Trash")


@pytest.mark.parametrize("names, delim, expected", [
    (["INBOX", "TRASH"], "/", "TRASH"),
    (["INBOX", "INBOX.Trash"], ".", "INBOX.Trash"),
    (["INBOX", "Courrier/Corbeille"], "/", "Courrier/Corbeille"),
    (["Old/Trash", "INBOX/Trash", "Trash"], "/", "Trash"),
    (["Old/Trash", "INBOX/Trash"], "/", "INBOX/Trash"),
    (["INBOX", "Trash"], "", "Trash"),  # a server without subfolders
])
def test_usual_names(names, delim, expected):
    assert find(*names, delim=delim) == expected


def test_the_flag_wins_over_the_names():
    assert find("Trash", "Bin", flags={"Bin": ("\\Trash",)}) == "Bin"


@pytest.mark.parametrize("name", ["INBOX/Trash archive", "Trash/2024", "my.trash"])
def test_other_folders_are_not_the_trash(name):
    with pytest.raises(RuntimeError, match="not found"):
        find("INBOX", name)


def test_an_ambiguous_name_is_refused():
    with pytest.raises(RuntimeError, match="Several folders"):
        find("INBOX", "Work/Trash", "Home/Trash")


def test_configured_names_ignore_the_case(monkeypatch):
    monkeypatch.setitem(common.FOLDER_NAMES, "\\Trash", ("Papierkorb",))
    assert find("INBOX", "PAPIERKORB") == "PAPIERKORB"
