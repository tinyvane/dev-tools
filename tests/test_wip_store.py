"""Private draft routing, identity checks and real Git transport guards."""
from concurrent.futures import ThreadPoolExecutor
import json
import subprocess

import pytest

from codesync import wip_store as store


PUBLIC = "git@github.com:owner/app.git"
PRIVATE = "https://github.com/owner/tool.git"
VAULT = "owner/codesync-private-wip"
ROWS = (
    "owner\t10\towner/app\tPUBLIC\tfalse\ttrue\tfalse\tfalse\n"
    "owner\t11\towner/tool\tPRIVATE\ttrue\tfalse\tfalse\tfalse\n"
    f"owner\t12\t{VAULT}\tPRIVATE\ttrue\tfalse\tfalse\tfalse\n"
)


def fake_gh(monkeypatch, data, code=0):
    calls = []

    def run(args, **kwargs):
        assert args[:2] == ["gh", "api"]
        calls.append(args)
        return subprocess.CompletedProcess(args, code, stdout=data)
    monkeypatch.setattr(store.proc, "run", run)
    return calls


def test_identity_namespace_and_single_inventory(monkeypatch):
    calls = fake_gh(monkeypatch, ROWS)
    inv = store.Inventory()
    with ThreadPoolExecutor(4) as pool:
        routes = list(pool.map(inv.resolve, [PUBLIC, PRIVATE] * 6))
    assert len(calls) == 1 and "--paginate" in calls[0]
    public, private = routes[:2]
    assert public.url == "git@github.com:owner/codesync-private-wip.git"
    assert public.ref("refs/codesync/wip/x") == "refs/codesync/private/10/wip/x"
    assert private.url == PRIVATE and private.target.number == 11
    assert private.ref("refs/codesync/wip/x") == "refs/codesync/wip/x"
    for url in ("https://github.com/" + VAULT, "git@github.com:owner/unknown",
                "git://github.com/owner/app", "https://github.com.evil/owner/app",
                "ssh://git@github.com:23/owner/app", "https://github.com/owner/../app"):
        with pytest.raises(store.Unavailable):
            inv.resolve(url)


@pytest.mark.parametrize("rows", [
    "", ROWS + ROWS, ROWS.splitlines()[0], ROWS.replace("PRIVATE", "PUBLIC"),
    ROWS.replace("12\t", "10\t"), ROWS.replace("12\t", "null\t"),
    ROWS.replace(VAULT, "other/vault"), ROWS.replace("PRIVATE\ttrue\tfalse", "PRIVATE\ttrue\ttrue"),
    ROWS.replace("false\tfalse\n", "false\ttrue\n"),
])
def test_no_fallback_for_invalid_or_unavailable_vault(monkeypatch, rows):
    fake_gh(monkeypatch, rows)
    with pytest.raises(store.Unavailable):
        store.Inventory().resolve(PUBLIC)


@pytest.mark.parametrize("change", [
    {"id": 99}, {"private": False}, {"visibility": "public"}, {"fork": True},
    {"archived": True}, {"disabled": True}, {"permissions": {}}, {"full_name": "owner/reused"},
])
def test_visibility_rechecked_on_each_write(monkeypatch, change):
    data = dict(id=12, full_name=VAULT, private=True, visibility="private",
                fork=False, archived=False, disabled=False, permissions={"push": True})
    target = store.Project(12, VAULT, True, False)
    fake_gh(monkeypatch, json.dumps(data))
    store._verify_private(target)
    fake_gh(monkeypatch, json.dumps({**data, **change}))
    with pytest.raises(store.Unavailable):
        store._verify_private(target)


def test_git_push_rewrite_checked_before_upload(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    route = store.Route(PRIVATE, store.Project(11, "owner/tool", True, False))
    subprocess.run(["git", "-C", str(tmp_path), "config",
                    "url.https://github.com/owner/app.git.pushInsteadOf", PRIVATE], check=True)
    monkeypatch.setattr(store, "_verify_private", lambda p: pytest.fail("rewrite accepted"))
    with pytest.raises(store.Unavailable):
        route._remote(tmp_path, write=True)
