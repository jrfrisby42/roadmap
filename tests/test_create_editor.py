"""CREATE-EDITOR-1: the rich description editor in CREATE mode, without images (roadmap.html only).

Create mode previously fell through to a plain #fDesc contenteditable (the `id==null` early return in
_frzInitModalNotes). This stage mounts the SAME Tiptap editor in create via `frzMountCreateNotes`, using
a create-only toolbar set `_FRZ_TB_CREATE` = the comment set MINUS the image button (inline image upload
needs an item id; Stage C is parked). Everything id-dependent is dropped in create: no _frzInsertImage
(image paste/drop swallowed, no half-upload), no _frzRehydrateEditorImages. The Type-template stamp is
routed through the editor's API when mounted (a raw #fDesc write under Tiptap desyncs its model). Cancel
still discards - the mount's _sync only mirrors editor HTML into the hidden #fDesc, never a server write.

These are STATIC SOURCE GUARDS (frontend behavior has no pytest harness; the rendered pass is done in the
browser). Each guard names its revert demonstration. server.py is untouched (client-only stage).
"""
import re
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
HTML = ROOT / "roadmap.html"
SERVER = ROOT / "server.py"


def _html():
    return HTML.read_text(encoding="utf-8", errors="replace")


def _init_modal_notes(src):
    return src.split("function _frzInitModalNotes(", 1)[1].split("function frzMountModalNotes(", 1)[0]


def _create_mount(src):
    return src.split("function frzMountCreateNotes(", 1)[1].split("\n  }", 1)[0]


def _stamp(src):
    return src.split("function _frzStampTypeTemplate(){", 1)[1].split("\n}", 1)[0]


def test_create_toolbar_set_excludes_image_keeps_the_six():
    """_FRZ_TB_CREATE (also the Admin type-template set) has no image button; PRECREATE-ATTACH-1 Stage C
    gives the New Item description its own _FRZ_TB_CREATE_IMG = that set + image."""
    src = _html()
    m = re.search(r"var _FRZ_TB_CREATE=(\[[^\]]*\]);", src)
    assert m, "_FRZ_TB_CREATE must be defined"
    arr = m.group(1)
    assert "'image'" not in arr, "the shared create/template set must NOT carry the image button"
    assert "var _FRZ_TB_CREATE_IMG=_FRZ_TB_CREATE.concat(['image']);" in src
    for b in ("'bold'", "'italic'", "'strike'", "'bullet'", "'ordered'", "'link'"):
        assert b in arr, f"the create toolbar must keep {b}"


def test_init_routes_create_to_the_create_mount_not_an_early_return():
    """Revert: restore `|| id==null) return;` and create mode falls back to the plain box (feature gone)."""
    body = _init_modal_notes(_html())
    assert "frzMountCreateNotes(fd)" in body, "create (id==null) must mount the create editor"
    assert "|| id==null) return" not in body, "the id==null early-return must be gone (that was the blocker)"
    # still gated the same way otherwise
    assert "!root || !frzRteEnabled() || !canEdit" in body, "gate stays root + rte flag + admin/editor"


def test_create_mount_uses_create_toolbar_and_no_id_dependencies():
    src = _html()
    cm = _create_mount(src)
    assert "buttons:_FRZ_TB_CREATE_IMG" in cm, "create mount uses the create set + image (Stage C)"
    assert "_frzInsertImage(" not in cm, "create must NOT call the item upload path (it needs an item id)"
    assert "_frzRehydrateEditorImages(" not in cm, "create must NOT call rehydrate (no stored inline images)"
    assert "_frzWireMentions(ed)" in cm, "mentions still wired (they degrade gracefully with no item)"
    # Stage C: an image paste goes through the draft upload and is marked so the document listener skips it
    assert "handlePaste" in cm and "e._frzInline=true; ed._frzDraftImg(f); return true;" in cm


def test_stamp_is_editor_aware():
    """Revert: drop the editor branch (always fd.innerHTML=html) and the stamp desyncs a mounted Tiptap
    (case 6: stamp invisible in the editor)."""
    st = _stamp(_html())
    assert "host._frzEd" in st, "the stamp must detect the mounted create editor"
    assert "setContent(" in st, "the stamp must route through the editor API when mounted"
    # the create-only + never-overwrite guarantees are unchanged
    assert "if(editingId!=null) return;" in st
    assert "fd.textContent.trim()===''" in st and "_frzStampedHTML" in st


def test_edit_mount_unchanged_invariant():
    """INVARIANT: edit mode keeps every comment-toolbar button (with image) and still rehydrates images.
    DESC-CHECKBOX-1: edit mode now uses _FRZ_TB_MODAL = the comment set + the checkbox list."""
    src = _html()
    em = src.split("function frzMountModalNotes(", 1)[1].split("function frzMountCreateNotes(", 1)[0]
    assert "buttons:_FRZ_TB_MODAL" in em, "edit mode uses the modal set"
    tb = lambda n: re.findall(r"'([a-z]+)'", re.search(r"var " + n + r"=(\[[^\]]*\]);", src).group(1))
    assert set(tb("_FRZ_TB_COMMENT")) <= set(tb("_FRZ_TB_MODAL")), "the modal set keeps every comment-set button (image included)"
    assert "task" in tb("_FRZ_TB_MODAL")
    assert "_frzRehydrateEditorImages(ed, id)" in em, "edit mode still rehydrates stored images"
    assert "'image'" in re.search(r"var _FRZ_TB_COMMENT=(\[[^\]]*\]);", src).group(1), \
        "the comment set (edit + comments) still has image - unchanged"


def test_no_new_tiptap_extension_and_no_underline():
    """Out of scope: no new extension, no underline (Part 3)."""
    src = _html()
    cm = _create_mount(src)
    assert "_frzMakeExtensions(T)" in cm, "create reuses the existing extension factory (no new extension)"
    assert "underline" not in cm.lower(), "underline is out of scope for this stage"


def test_server_untouched_client_only():
    py = SERVER.read_text(encoding="utf-8", errors="replace")
    for sym in ("frzMountCreateNotes", "_FRZ_TB_CREATE"):
        assert sym not in py, "CREATE-EDITOR-1 is client-only; no symbol in server.py"
