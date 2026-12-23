"""PRECREATE-ATTACH-1 Stage C: images inside the description while CREATING an item.

The New Item description editor uploads an image through the create-mode draft path (it also lists under
Attachments) and inserts <img data-att-key="intake/{team}/..."> with a local preview. On create, the server
promotes the pending files as in Stage A and then repoints each inline image to its items/{pid}/ key. An
image whose file did not make it (removed from the list, bad token, failed copy) is taken out of the
description, never left pointing at intake/ (the lifecycle rule deletes those objects).
"""
import pathlib

import server
from tests.test_precreate_attach import _FakeS3, _item, _pending
import pytest


@pytest.fixture(autouse=True)
def _listed_statuses(team, allow_statuses):
    # RELEASE-C: the statuses these tests use must be in the Org's list (the server refuses any other).
    allow_statuses(team, "New", "Done", "Blocked", "Resolved", "Closed")


HTML = (pathlib.Path(__file__).resolve().parent.parent / "roadmap.html").read_text(encoding="utf-8", errors="replace")


def _img(key, alt="shot.png"):
    return f'<img data-att-key="{key}" alt="{alt}">'


def _create(client, admin_headers, name, desc, pending):
    r = client.post("/api/projects", json={"name": name, "status": "New", "description": desc,
                                           "pendingAttachments": pending}, headers=admin_headers)
    assert r.status_code in (200, 201), r.text
    return r.json()


def test_inline_image_is_repointed_to_the_promoted_key(client, team, admin_headers, monkeypatch):
    monkeypatch.setattr(server, "_s3_client", lambda: _FakeS3())
    key = f"intake/{team}/u1/shot.png"
    body = _create(client, admin_headers, "Inline", f"<p>before</p>{_img(key)}<p>after</p>",
                   [_pending(team, "admin", uuid="u1", key=key)])
    it = _item(client, admin_headers, "Inline")
    new = "items/%s/u1/shot.png" % it["id"]
    want = "<p>before</p>" + _img(new) + "<p>after</p>"
    assert it["description"] == want
    assert body["description"] == want                        # the client's copy matches what is stored
    assert [a["key"] for a in it["attachments"]] == [new]


def test_image_whose_file_was_removed_is_taken_out(client, team, admin_headers, monkeypatch):
    monkeypatch.setattr(server, "_s3_client", lambda: _FakeS3())
    k1, k2 = f"intake/{team}/a1/one.png", f"intake/{team}/a2/two.png"
    _create(client, admin_headers, "Removed", f"<p>x</p>{_img(k1, 'one.png')}{_img(k2, 'two.png')}",
            [_pending(team, "admin", uuid="a1", name="one.png", key=k1)])          # two.png was removed
    it = _item(client, admin_headers, "Removed")
    assert it["description"] == "<p>x</p>" + _img("items/%s/a1/one.png" % it["id"], "one.png")


def test_bad_token_and_failed_copy_images_are_taken_out(client, team, admin_headers, monkeypatch):
    fake = _FakeS3(fail_copy=True)
    monkeypatch.setattr(server, "_s3_client", lambda: fake)
    k1, k2 = f"intake/{team}/b1/a.png", f"intake/{team}/b2/b.png"
    body = _create(client, admin_headers, "Dropped", f"{_img(k1, 'a.png')}<p>kept</p>{_img(k2, 'b.png')}",
                   [_pending(team, "admin", uuid="b1", name="a.png", key=k1, token="forged"),
                    _pending(team, "admin", uuid="b2", name="b.png", key=k2)])
    assert sorted(body["attachmentsDropped"]) == ["a.png", "b.png"]
    assert _item(client, admin_headers, "Dropped")["description"] == "<p>kept</p>"


def test_another_users_intake_key_never_survives(client, team, admin_headers, monkeypatch):
    """A description naming someone else's intake/ upload (no matching pending file) loses the image."""
    monkeypatch.setattr(server, "_s3_client", lambda: _FakeS3())
    _create(client, admin_headers, "Foreign", "<p>hi</p>" + _img("intake/%s/zz/portal.png" % team), [])
    assert _item(client, admin_headers, "Foreign")["description"] == "<p>hi</p>"


def test_description_without_draft_images_is_untouched(client, team, admin_headers, monkeypatch):
    monkeypatch.setattr(server, "_s3_client", lambda: _FakeS3())
    desc = '<p>a</p><img src="https://example.com/x.png"><p>b</p>'
    _create(client, admin_headers, "Plain", desc, [_pending(team, "admin", uuid="p1")])
    assert _item(client, admin_headers, "Plain")["description"] == desc


def test_repoint_helper_keeps_other_attributes():
    html = '<p>t</p><img alt="x" data-att-key="intake/t/u/x.png" title="y"><img data-att-key="intake/t/v/z.png">'
    out = server._repoint_draft_images(html, {"intake/t/u/x.png": "items/5/u/x.png"})
    assert out == '<p>t</p><img alt="x" data-att-key="items/5/u/x.png" title="y">'


# ── client ───────────────────────────────────────────────────────────────────
def test_client_create_editor_inserts_through_the_draft_upload():
    assert "if(ed && ed._frzDraftImg){ ed._frzDraftImg(file); return; }" in HTML     # toolbar button route
    assert "_call('_frzUploadDraftAtt', file, true)" in HTML
    assert "insertContentAt(pos, [{ type:'image', attrs:{ 'data-att-key':entry.key, src:src" in HTML
    assert "if(e._frzInline) return;" in HTML                                         # no double upload on paste
    assert "async function _frzUploadDraftAtt(file, inline){" in HTML
    assert "return _frzPendingAtts.indexOf(entry) > -1 ? entry : null;" in HTML
    assert "window._frzCreateDropImg(a.key)" in HTML and "window._frzCreateDropImg=function(key){" in HTML
