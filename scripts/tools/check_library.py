"""Copy models, place them on the real desktop and reopen the relocated library in another process."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from check_stage import ROOT, capture, ready, run, wait_for


async def first(shell, folder):
    import flet_anim as anim
    from pages import walk

    from app.ui import routes

    def item(key):
        return next((c for c in walk(shell.page.views[0]) if getattr(c, "key", None) == key), None)

    def field(key):
        return next((c for c in walk(shell.page._dialogs.controls) if getattr(c, "key", None) == key), None)

    store, desktop = shell.library, shell.desktop
    assert not store.state.entries and not desktop.state.automatic
    await wait_for(lambda: item("start:demo"))
    await capture(shell, "welcome")
    original = anim.sample("spine")
    source = folder / "source"
    shutil.copytree(original.parent, source)
    (source / "unrelated.txt").write_text("not a dependency", encoding="utf-8")
    await shell.open_model(source / original.name)
    await ready(shell.viewer)
    shell.viewer.set_speed(1.5)
    button = await wait_for(lambda: item("copy-from-stage"))
    button.on_click(None)
    await wait_for(lambda: store.state.entries and not store.state.scanning)
    shell.enter(routes.LIBRARY)
    entry, = store.state.entries
    assert entry.storage == "managed"
    assert not (Path(entry.path).parent / "unrelated.txt").exists()
    shutil.rmtree(source)
    await wait_for(lambda: item(f"edit:{entry.id}"))
    item(f"edit:{entry.id}").on_click(None)
    await wait_for(lambda: field("library-save"))
    field("library-alias").value = "Lumi · 晴空"
    field("library-tags").value = "日常，蓝色"
    field("library-alias").update()
    field("library-tags").update()
    await capture(shell, "details")
    field("library-save").on_click(None)
    await wait_for(lambda: store.state.entries[0].alias == "Lumi · 晴空")
    entry, = store.state.entries
    await store.toggle_favorite(entry)
    await shell.open_model(entry.path)
    await ready(shell.viewer)
    view = shell.viewer
    assert view.state.name == "Lumi · 晴空"
    assert view.state.speed == 1.5
    view.play_action(next(a.index for a in view.state.actions if a.motion == "wave"))
    view.set_speed(.75)
    view.set_layers("peach")
    view.toggle_mirror()
    await view.player.flush()
    number = await desktop.put("wallpaper")
    assert number, "Could not place Lumi"
    await desktop.configure(number, scale=.78, x=121, y=154, opacity=.84)
    if not desktop._windows[number].player.paused:
        desktop.toggle_play(number)
    first = desktop._windows[number].settings
    assert first.mode == "wallpaper"
    count = 1
    haru = ROOT / ".models/live2d/Haru/Haru.model3.json"
    if haru.is_file() and anim.available("live2d"):
        count = 2
        player = view.player
        await store.copy_models(str(haru))
        live = next(e for e in store.state.entries if e.kind == "live2d")
        await desktop.place_entry(live, "desktop")
        assert view.player is player and player.mounted
        assert len(desktop.state.pets) == 2 and desktop.state.pets[-1].mode == "desktop"
        second = desktop.state.pets[-1].number
        for scale in (1.1, .68, .85):
            await desktop.configure(second, x=620, y=146, scale=scale)
            assert second in desktop._windows and desktop._windows[second].settings.scale == scale
            await desktop._windows[second].player.flush(timeout=5)
    assert shell.arrange()
    await wait_for(lambda: item("cast-library"))
    item("cast-library").on_click(None)
    extra = next((e for e in store.state.entries if e.kind == "live2d"), entry)
    add = await wait_for(lambda: field(f"include:{extra.id}"))
    add.on_click(None)
    await wait_for(lambda: not shell.trial.working and len(shell.trial.draft.cast.layers) == 2)
    shell.trial.draft.seek(.4)
    assert shell.arrange("sequence")
    await wait_for(lambda: item("take-add"))
    item("take-add").on_click(None)
    await wait_for(lambda: item("take-1-start"))
    item("take-1-start").on_change(SimpleNamespace(control=SimpleNamespace(value="0.125")))
    await wait_for(lambda: not item("take-settings").disabled)
    item("sequence-time").on_change(SimpleNamespace(control=SimpleNamespace(value=1.85)))
    shell.go_back()
    await ready(view)
    assert store.library.record(entry.id, "cast", "viewer")["time"] == .4
    assert store.library.record(entry.id, "sequence", "viewer")["time"] == 1.85
    shell.enter(routes.LIBRARY)
    saved = store.library.record(entry.id, "playback")
    assert saved["action"] == "wave" and saved["speed"] == .75 and saved["mirrored"], saved
    await wait_for(lambda: item(f"place:{entry.id}"))
    await capture(shell, "collection")
    shell.enter(routes.DESKTOP)
    await wait_for(lambda: item("desktop-save"))
    canvas = await wait_for(lambda: item("desktop-map"))
    box = item(f"desktop-map-{number}")
    start = SimpleNamespace(local_position=SimpleNamespace(x=box.left + box.width / 2, y=box.top + box.height / 2))
    end = SimpleNamespace(local_position=SimpleNamespace(x=start.local_position.x + 15, y=start.local_position.y + 25))
    canvas.on_pan_down(start)
    canvas.on_pan_update(end)
    canvas.on_pan_end(None)
    await wait_for(lambda: desktop.state.selected == number and desktop.state.pets[0].frame.y > first.y)
    motion = await wait_for(lambda: item(f"pet-motion-{number}"))
    idle = next(a.index for a in view.state.actions if a.motion == "idle")
    wave = next(a.index for a in view.state.actions if a.motion == "wave")
    motion.on_select(SimpleNamespace(control=SimpleNamespace(value=str(idle))))
    assert desktop.state.pets[0].motion == idle
    motion.on_select(SimpleNamespace(control=SimpleNamespace(value=str(wave))))
    item(f"pet-speed-{number}").on_change_end(SimpleNamespace(control=SimpleNamespace(value=1.25)))
    assert desktop.state.pets[0].speed == 1.25 and view.state.speed == .75
    item(f"pet-mirror-{number}").on_click(None)
    await wait_for(lambda: desktop.state.pets[0].mirror)
    if not desktop._windows[number].player.paused:
        desktop.toggle_play(number)
    await capture(shell, "positions")
    item("desktop-save").on_click(None)
    await wait_for(lambda: desktop.state.saved and item("desktop-auto"))
    assert desktop.state.saved == len(desktop._windows) == count
    base = desktop.state.pets[0].frame
    await desktop.move(number, 30, 10)
    with patch("app.ui.services.dialogs.prompt_text", return_value="晴天"):
        item("desktop-save-as").on_click(None)
        await wait_for(lambda: desktop.state.layout_name == "晴天" and len(desktop.state.layouts) == 2)
    previous_windows = dict(desktop._windows)
    with patch("app.ui.services.dialogs.confirm", return_value=False) as dialog:
        await desktop.restore_layout("")
        dialog.assert_awaited_once()
    assert desktop._windows == previous_windows and desktop.state.layout_name == "晴天"
    await store.remove_folder(next(r.path for r in store.state.roots if r.id == entry.folder_id))
    with patch("app.ui.services.dialogs.confirm", return_value=True) as dialog:
        await desktop.restore_layout("")
        dialog.assert_not_awaited()
    assert desktop._windows == previous_windows and desktop.state.pets[0].frame.x == base.x + 30
    await store.unarchive(entry.folder_id)
    item("desktop-auto").on_change(SimpleNamespace(control=SimpleNamespace(value=True)))
    await wait_for(lambda: desktop.state.automatic)
    await capture(shell, "layout")
    for name, n in desktop.state.layouts:
        assert n == count and len(desktop._windows) == count
        assert not any(str(folder) in str(data) for _, data in store.library.desktop(name))
    (folder / "expected.json").write_text(json.dumps([
        [w.settings.mode, w.settings.x, w.settings.y, w.settings.opacity, w.settings.scale, w.player.paused, w.settings.mirror]
        for w in desktop._windows.values()]), encoding="utf-8")
    if not shell.state.layout.compact:
        shell.enter(routes.SETTINGS)
        copies = folder / "copies"
        copies.mkdir()
        button = await wait_for(lambda: item("library-backup"))
        with patch("app.ui.services.pickers.pick_target", return_value=str(copies)):
            button.on_click(None)
            await wait_for(lambda: not store.state.backing_up and list(copies.glob("Fuwamado-*/library.db")))
        print("Saved an online backup through Settings", flush=True)
    print("Copied and opened without the source, saved playback and window settings", flush=True)


async def restart(shell, folder):
    from pages import walk

    from app.ui import routes

    store, desktop = shell.library, shell.desktop
    entries = store.state.entries
    assert all(Path(entry.path).is_relative_to((folder / "data" / "vault").resolve()) for entry in entries)
    lumi = next(e for e in entries if e.kind == "spine")
    assert lumi.favorite and lumi.tags == ("日常", "蓝色") and lumi.opens == 1
    expected = json.loads((folder / "expected.json").read_bytes())
    assert desktop.state.automatic and desktop.state.saved == len(expected)
    assert desktop.state.layout_name == "晴天" and len(desktop.state.layouts) == 2
    await wait_for(lambda: not desktop.state.opening and len(desktop.state.pets) == len(expected))
    assert len(desktop.portraits) == len(expected)
    for window, values in zip(desktop._windows.values(), expected, strict=True):
        s = window.settings
        actual = [s.mode, s.x, s.y, s.opacity, s.scale, window.player.paused, s.mirror]
        assert actual == values, (actual, values)
    player = next(iter(desktop._windows.values())).player
    assert player.state["animation"] == "wave" and player.speed == 1.25, (player.state, player.speed)
    assert shell.viewer.player is None
    shell.enter(routes.DESKTOP)
    await capture(shell, "restored")
    with patch("app.ui.services.dialogs.confirm", return_value=True):
        await desktop.restore_layout("")
    assert len(desktop.state.pets) == len(expected) and not desktop.state.incomplete
    assert desktop.state.layout_name == "" and desktop.state.pets[0].frame.x == expected[0][1] - 30
    print("Switched to the other named layout after preflight, preserving both snapshots", flush=True)
    await desktop.dismiss()
    assert not desktop.state.pets and not desktop._layers and not desktop.portraits
    await capture(shell, "saved")
    button = next(c for c in walk(shell.page.views[0]) if getattr(c, "key", None) == "desktop-restore")
    button.on_click(None)
    await wait_for(lambda: not desktop.state.opening and len(desktop.state.pets) == len(expected))
    await desktop.dismiss()
    print(f"Restored {len(expected)} model(s) twice with positions, modes, scale, opacity, motion, speed, pauses and tags", flush=True)
    await shell.open_model(lumi.path)
    try:
        await ready(shell.viewer)
    except TimeoutError:
        player = shell.viewer.player
        print("Viewer after restore:", shell.state.destination, shell.viewer.state.phase,
              "mounted", bool(player and player.mounted), "frames", player.frames_rendered if player else None,
              "visibility", shell.page.app_visible, flush=True)
        await capture(shell, "viewer-timeout")
        raise
    view = shell.viewer
    assert view.state.actions[view.state.action].motion == "wave"
    assert view.state.speed == .75 and view.state.mirrored and view.current_look() == "peach", view.current_look()
    print("Restored per-model look, stage motion, mirror and speed independently of the desktop", flush=True)
    assert shell.arrange()
    await wait_for(lambda: not shell.trial.drafts.loading)
    draft = shell.trial.draft
    assert draft.time == .4 and draft.index == 1 and len(draft.cast.layers) == 2
    if len(expected) > 1:
        assert draft.layer.source.kind == "live2d" and Path(draft.layer.source.path).is_file()
    await wait_for(lambda: any(getattr(c, "key", None) == "cast-picture" for c in walk(shell.page.views[0])))
    await capture(shell, "mixed-draft")
    assert shell.arrange("sequence")
    _, sequence, t = shell.viewer.sequence_draft
    assert sequence.current.selected == 1 and sequence.current.take.start == .125 and t == 1.85
    shell.go_back()
    print("Rebound a multi-model draft and restored the sequence, trims and both cursors", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compact", action="store_true")
    parser.add_argument("--step", choices=("first", "restart"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.step:
        import flet_anim as anim

        folder = Path(os.environ["FUWAMADO_CHECK_LIBRARY"]).resolve()
        check = first if args.step == "first" else restart
        sys.exit(0 if run(folder, args.compact, anim.sample("spine"), "spine", check) else 1)
    with tempfile.TemporaryDirectory(prefix="fuwamado-library-") as tmp:
        for step in ("first", "restart"):
            folder = Path(tmp) / step
            folder.mkdir()
            if step == "restart":
                previous = Path(tmp) / "first"
                if args.compact:
                    (previous / "data").rename(folder / "data")
                else:
                    snapshot, = (previous / "copies").glob("Fuwamado-*")
                    snapshot.rename(folder / "data")
                    (previous / "data").rename(previous / "offline")
                (previous / "expected.json").rename(folder / "expected.json")
            env = dict(os.environ, FUWAMADO_CHECK_LIBRARY=str(folder))
            subprocess.run([sys.executable, __file__, *sys.argv[1:], "--step", step], env=env, check=True)


if __name__ == "__main__":
    main()
