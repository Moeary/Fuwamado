"""Compose an editable Live2D motion from selected parameter layers, with a private preview."""
from __future__ import annotations

import asyncio
from pathlib import Path

import flet as ft

from ...core import recipes
from ...core.animation_render import safe_name
from ...i18n import tr
from ...live2d.mixing import MAX_LAYERS, Mix
from ..icons import AppIcon, StateIcon
from ..services import pickers
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..stores.live_mix import Draft
from ..theme import palette_for
from ..tokens import Space
from .bake_dialog import Trial
from .form import note, number_input, scroll_form, text_input
from .stage import backdrop
from .stage_panel import use_scrubber


def title():
    return tr("Live2D motion mixer", "Live2D 动作混合", "Live2D モーション合成")


def _kinds():
    return {"motion": tr("Motion", "动作", "モーション"), "gaze": tr("Gaze", "视线", "視線"),
            "blink": tr("Blink", "眨眼", "まばたき"), "breath": tr("Breath", "呼吸", "呼吸"),
            "wave": tr("Oscillate", "周期摆动", "周期運動")}


@ft.component
def Preview(trial, draft, width, playing, play, change):
    shell = use_shell()
    picture, display = ft.use_state(None)
    error, report = ft.use_state("")
    stamp = ft.use_ref()
    height = min(295., width * .84)
    mix, t = draft.mix, draft.time
    goal = mix, t, playing, width
    stamp.current = goal
    scrub = use_scrubber(trial, width, mix.source, playing)
    active = draft.layer and draft.layer.kind == "gaze"
    flip = -1 if draft.doc.state.mirrored else 1

    def cancelled():
        return goal != stamp.current or trial.stale()

    async def paint():
        await asyncio.sleep(.11 if playing else .012)
        if cancelled():
            return
        try:
            data = await draft.preview(mix, t, playing, width / height, cancelled, scrub=None if playing else scrub)
            if not cancelled():
                display((goal, data))
                report("")
        except InterruptedError:
            pass
        except REFUSED as exc:
            if not cancelled():
                report(str(exc))

    def point(e):
        change(draft.point, flip * (2 * e.local_position.x / width - 1), 1 - 2 * e.local_position.y / height)

    def seek(t):
        play(False)
        change(setattr, draft, "time", min(mix.duration, max(0., t)))

    ft.use_effect(paint, [goal])
    canvas = []
    if picture:
        canvas.append(ft.Image(key="mix-image", width=width, height=height, fit=ft.BoxFit.FILL, src=picture[1]))
    if active and not playing and draft.layer.points:
        x, y = draft.layer.gaze(t)
        canvas.append(ft.Container(left=(width - 12) * (flip * x + 1) / 2, top=(height - 12) * (1 - y) / 2,
                                    width=12, height=12, border_radius=6, bgcolor=palette_for(shell.page).primary,
                                    border=ft.Border.all(2, palette_for(shell.page).on_primary)))
    if not picture or picture[0] != goal:
        canvas.append(ft.ProgressBar(top=0, left=0, right=0, height=3))
    stage = ft.Container(width=width, height=height, **backdrop(shell, trial.store.state.backdrop),
                         content=ft.Stack(controls=canvas))
    if active and not playing:
        stage = ft.GestureDetector(key="mix-aim", mouse_cursor=ft.MouseCursor.CLICK, on_tap_up=point, content=stage)
    start, span = draft.flow()
    rows = [stage, ft.Row(spacing=0, controls=[
        ft.IconButton(icon=StateIcon.PLAY_PAUSE.pick(playing), disabled=mix.duration < .05,
                      key="mix-loop", tooltip=tr("Preview up to 4 seconds", "循环预览最多 4 秒", "最大 4 秒をプレビュー"),
                      on_click=lambda _e: play(not playing)),
        ft.Slider(key="mix-cursor", expand=True, max=mix.duration, value=t, on_change=lambda e: seek(float(e.control.value))),
        number_input(shell, "s", t, seek, width=80)])]
    if error:
        rows.append(ft.Text(error, color=palette_for(shell.page).danger.fg))
    if playing:
        rows.append(note(shell, f"{start:.2f} – {start + span:.2f} s  ·  15 fps"))
    elif active:
        rows.append(note(shell, tr("Click the preview to set gaze here.", "点击预览画面，记录当前时刻的视线目标。",
                                   "プレビューをクリックして現在時刻の視線を設定します。")))
        points = draft.layer.points
        here = any(abs(at - t) <= 1e-6 for at, *_ in points)
        rows.append(ft.Row(wrap=True, spacing=0, controls=[
            ft.TextButton(tr("Center", "回正", "中央"), on_click=lambda _e: change(draft.point, 0., 0.)),
            ft.IconButton(icon=AppIcon.DELETE_KEY, disabled=not here, on_click=lambda _e: change(draft.point),
                          tooltip=tr("Delete target", "删除该目标", "視線キーを削除")),
            ft.Dropdown(dense=True, width=min(width, 173), menu_height=210, disabled=not points, key=f"aim-{t}",
                        hint_text=tr(f"{len(points)} targets", f"{len(points)} 个目标", f"目標 {len(points)} 件"),
                        options=[ft.DropdownOption(key=str(at), text=f"{at:.3f} s") for at, *_ in points],
                        on_select=lambda e: seek(float(e.control.value)))]))
    return ft.Column(tight=True, width=width, spacing=Space.XS, controls=rows)


@ft.component
def Mask(draft, row, change):
    shell = use_shell()
    query, search = ft.use_state("")
    ids = row.targets(draft.doc.session)
    selected = frozenset(row.mask or ids)
    visible = [k for k in ids if query.strip().casefold() in k.casefold()]

    def replace(keys):
        if keys:
            change(draft.edit, mask=tuple(k for k in ids if k in keys) if len(keys) < len(ids) else ())

    def toggle(k):
        return ft.Checkbox(label=k, value=k in selected, disabled=selected == {k},
                        on_change=lambda e: replace(selected | {k} if e.control.value else selected - {k}))

    return ft.ExpansionTile(title=ft.Text(tr("Parameter mask", "作用参数", "対象パラメータ") + f"   {len(selected)} / {len(ids)}"),
          dense=True, controls=[
              text_input(shell, tr("Search by ID", "搜索 ID", "ID を検索"), query, on_change=search, prefix_icon=AppIcon.SEARCH),
              ft.Row(spacing=0, wrap=True, controls=[
                  ft.TextButton(tr("All", "全部", "すべて"), on_click=lambda _e: replace(ids)),
                  ft.TextButton(tr("Only matches", "仅匹配项", "一致のみ"), disabled=not visible, on_click=lambda _e: replace(visible)),
                  ft.TextButton(tr("Exclude", "排除匹配项", "一致を除外"), disabled=not selected.difference(visible),
                                on_click=lambda _e: replace(selected.difference(visible)))]),
              ft.Container(height=min(164, max(48, len(visible) * 48)), content=ft.ListView(spacing=0, controls=[toggle(k) for k in visible[:120]])),
              *([note(shell, tr("Showing first 120", "仅显示前 120 项", "先頭 120 件を表示"))] if len(visible) > 120 else [])])


@ft.component
def Settings(draft, width, change):
    shell = use_shell()
    mix, layer = draft.mix, draft.layer
    labels = _kinds()

    def icon(symbol, caption, fn, *args, off=False):
        return ft.IconButton(icon=symbol, tooltip=caption, on_click=lambda _e: change(fn, *args), disabled=off)

    def add(kind, label):
        return ft.TextButton(label, key="mix-add-" + kind, icon=AppIcon.ADD, disabled=len(mix.layers) >= MAX_LAYERS,
                             on_click=lambda _e: change(draft.add, kind))

    def number(key, label):
        return number_input(shell, label, getattr(layer, key), lambda v: change(draft.edit, **{key: v}), width=min(106, (width - 3 * Space.XS) / 4 if width >= 388 else (width - Space.XS) / 2))

    def check(key, label):
        return ft.Checkbox(label=label, width=99 if key in ("muted", "repeat", "reverse") else None, value=getattr(layer, key),
                           on_change=lambda e: change(draft.edit, **{key: e.control.value}))

    def fraction(key, label):
        return ft.Row(spacing=0, controls=[ft.Text(label),
            ft.Slider(key="mix-" + key, expand=True, max=1., value=getattr(layer, key),
                      on_change_start=lambda _e: setattr(draft, "group", ""),
                      on_change=lambda e: change(draft.edit, key, **{key: float(e.control.value)})),
            number_input(shell, "%", 100 * getattr(layer, key), lambda v: change(draft.edit, **{key: v / 100}), width=78)])

    def caption(i, item):
        label = f"{i + 1}  ·  " + labels[item.kind]
        if item.source:
            label += f"  /  {item.source}"
        return label + ("  ·  " + tr("Muted", "已停用", "ミュート") if item.muted else "")

    rows = [ft.Row(wrap=True, spacing=0, run_spacing=0, controls=[add(k, v) for k, v in labels.items() if k in draft.kinds])]
    if not layer:
        rows.append(note(shell, tr("Add a layer. Later layers blend over earlier ones.", "请添加一层，后面的层会在前面各层的结果上混合。",
                                   "レイヤーを追加してください。後のレイヤーほど上に重なります。")))
    else:
        rows.extend([
            ft.Dropdown(key=f"mix-index-{draft.index}", width=width, dense=True, menu_height=244, value=str(draft.index),
                  label=tr("Layers, applied in order", "按编号依次混合", "番号順に合成"),
                  options=[ft.DropdownOption(key=str(i), text=caption(i, item)) for i, item in enumerate(mix.layers)],
                  on_select=lambda e: change(draft.select, int(e.control.value))),
            ft.Row(wrap=True, spacing=0, controls=[
                check("muted", tr("Mute", "停用", "ミュート")),
                icon(AppIcon.UP, tr("Earlier", "提前", "前へ"), draft.move, -1, off=draft.index == 0),
                icon(AppIcon.DOWN, tr("Later", "推后", "後へ"), draft.move, 1, off=draft.index + 1 == len(mix.layers)),
                icon(AppIcon.COPY, tr("Duplicate", "复制本层", "複製"), draft.update,
                     (*mix.layers, layer), len(mix.layers), off=len(mix.layers) >= MAX_LAYERS),
                icon(AppIcon.DELETE, tr("Remove", "移除本层", "削除"), draft.remove)])])
        if layer.kind in ("motion", "wave"):
            choices = draft.alternates if layer.kind == "motion" else draft.doc.limits
            rows.append(ft.Dropdown(key="mix-source-" + layer.source, dense=True, width=width, menu_height=216,
                       value=layer.source, label=labels[layer.kind], editable=True, enable_filter=True,
                       options=[ft.DropdownOption(key=k, text=k) for k in choices],
                       on_select=lambda e: change(draft.edit, source=e.control.value, mask=())))
        rows.append(fraction("weight", tr("Weight", "权重", "重み")))
        if layer.kind == "gaze":
            rows.append(fraction("head", tr("Head", "头部跟随", "頭の追従")))
        if layer.kind != "blink":
            flags = [check("additive", tr("Add from default", "叠加相对默认值的变化", "初期値との差を加算"))]
            if layer.kind == "motion":
                flags.extend([check("repeat", tr("Loop", "循环", "ループ")), check("reverse", tr("Reverse", "倒放", "逆再生"))])
            rows.append(ft.Row(wrap=True, spacing=0, run_spacing=0, controls=flags))
        timing = []
        if layer.kind != "gaze":
            timing.extend([number("speed", tr("Speed ×", "速度 ×", "速度 ×")) if layer.kind == "motion" else
                           number("period", tr("Period (s)", "周期 (秒)", "周期 (秒)")),
                           number("offset", tr("Offset (s)", "起始偏移 (秒)", "オフセット (秒)"))])
        timing.extend([number("start", tr("In (s)", "起点 (秒)", "開始 (秒)")), number("end", tr("Out (s)", "终点 (秒)", "終了 (秒)")),
                       number("fade_in", tr("Fade in", "淡入 (秒)", "フェードイン")),
                       number("fade_out", tr("Fade out", "淡出 (秒)", "フェードアウト"))])
        rows.extend([ft.Row(wrap=True, spacing=Space.XS, controls=timing),
                     note(shell, tr("Out 0 plays to the end.", "终点填 0 表示持续到主动作结束。", "終了 0 で最後まで再生します。"))])
        if len(layer.targets(draft.doc.session)) > 1:
            rows.append(Mask(draft, layer, change))
    return ft.Column(controls=rows, spacing=Space.SM, tight=True, width=width)


@ft.component
def MixEditor(trial, draft):
    shell = use_shell()
    revision, refresh = ft.use_state(0)
    playing, play = ft.use_state(False)
    fps, set_fps = ft.use_state(min(120., max(1., trial.store.frame_rate)))
    precision, reduce = ft.use_state(.001)
    progress, update = ft.use_state(None)
    ready, show = ft.use_state(None)
    error, report = ft.use_state("")
    if trial.stale():
        return ft.Container()
    width = shell.state.layout.dialog_width(850)
    wide = width >= 665
    left = round(width * .46) if wide else width - 10
    right = width - left - 26 if wide else width - 10
    mix = draft.mix
    session = draft.doc.session
    busy = progress is not None
    stamp = mix, fps, precision
    bake, tracks = ready[1:] if ready and ready[0] == stamp else (None, {})
    palette = palette_for(shell.page)

    def change(fn, *args, **fields):
        if trial.busy or trial.stale():
            return
        try:
            fn(*args, **fields)
            report("")
        except REFUSED as exc:
            report(str(exc))
        refresh(revision + 1)

    def cancel(_e):
        trial.close(None)
        shell.dismiss_dialog()

    async def load(_e):
        try:
            paths = await pickers.pick_files(tr("Open composition", "打开混合预设", "合成設定を開く"), ["json"], multiple=False)
            if paths and not trial.stale():
                payload = await asyncio.to_thread(recipes.read, Path(paths[0]))
                change(draft.commit, Mix.read(session, trial.source, payload), 0)
        except REFUSED as exc:
            report(str(exc))

    async def save(_e):
        try:
            path = await shell._export_file(tr("Save composition", "保存混合预设", "合成設定を保存"), safe_name(trial.name) + ".mix", ".json")
            if path:
                await asyncio.to_thread(recipes.save, path, mix.data())
                await shell.saved(tr("Composition saved", "混合预设已保存", "合成設定を保存しました"), path)
        except REFUSED as exc:
            report(str(exc))

    async def sample(_e):
        if trial.busy or trial.stale():
            return
        trial.busy = True
        report("")
        update(0.)
        try:
            result = await mix.sample(fps, cancelled=trial.stale, progress=update)
            keys = await asyncio.to_thread(result.curves, session, precision)
            if not trial.stale():
                show((stamp, result, keys))
                if not keys:
                    report(tr("The layers produce no change at this frame rate.", "当前帧率下，各层未产生变化。",
                              "このフレームレートでは変化がありません。"))
        except InterruptedError:
            pass
        except REFUSED as exc:
            if not trial.stale():
                report(str(exc))
        finally:
            trial.busy = False
            if not trial.stale():
                update(None)

    def apply(_e):
        if not trial.stale() and tracks and mix is draft.mix:
            try:
                trial.store.bake_motion(trial.name.strip(), bake, tracks)
                cancel(None)
            except REFUSED as exc:
                report(str(exc))

    async def export(_e):
        if not trial.stale() and tracks:
            try:
                await shell.editing.export_json(tr("Save mixed motion", "保存混合动作", "合成モーションを保存"),
                                                (trial.name.strip() or "Mixed") + ".motion3", bake.motion(session, tracks))
            except REFUSED as exc:
                report(str(exc))

    base = trial.source or tr("Default pose", "默认姿态", "デフォルト")
    top = ft.Row(wrap=True, spacing=0, run_spacing=0, controls=[
          ft.IconButton(icon=AppIcon.UNDO, tooltip=tr("Undo", "撤销", "元に戻す"), disabled=not draft.history or busy,
                        on_click=lambda _e: change(draft.undo)),
          ft.IconButton(icon=AppIcon.REDO, tooltip=tr("Redo", "重做", "やり直す"), disabled=not draft.future or busy,
                        on_click=lambda _e: change(draft.undo, True)),
          ft.TextButton(tr("Load", "读取预设", "読み込む"), icon=AppIcon.OPEN_FILE, on_click=load, disabled=busy),
          ft.TextButton(tr("Save preset", "保存预设", "設定を保存"), icon=AppIcon.SAVE, on_click=save, disabled=busy)])
    tools = [note(shell, f"{base}   ·   {mix.duration:.3f} s", lines=2),
             Preview(trial, draft, left, playing, play, change)]
    if not trial.source:
        tools.append(number_input(shell, tr("Duration (s)", "时长 (秒)", "長さ (秒)"), mix.duration,
                       lambda v: change(draft.update, mix.layers, duration=v), width=128, disabled=busy))
    tools.extend([text_input(shell, tr("New motion", "新动作名称", "新規モーション名"), trial.name,
                             on_change=lambda text: setattr(trial, "name", text), key="mix-name", width=left),
                  ft.Row(controls=[
                      number_input(shell, "FPS", fps, lambda n: change(set_fps, n), width=80, disabled=busy),
                      ft.Dropdown(key="mix-precision", dense=True, expand=True, menu_height=225,
                                  label=tr("Max error", "最大误差", "最大誤差"), value=str(precision), disabled=busy,
                                  options=[ft.DropdownOption(key=str(p), text=f"{p:.2%}" if p else tr("Per frame", "逐帧", "全フレーム"))
                                           for p in (0., .0005, .001, .002, .005, .01)],
                                  on_select=lambda e: reduce(float(e.control.value)))])])
    config = [top, ft.Container(content=Settings(draft, right, change), disabled=busy),
              note(shell, tr("Only parameter layers are mixed. Sound, parts and events stay with the base. Manual holds and live effects are off.",
                         "只混合参数。声音、部件和事件沿用主动作，预览与副本关闭手动锁定和实时效果。",
                         "パラメータのみ合成。音声、パーツ、イベントはベースを維持。手動固定とリアルタイム効果はオフです。"))]
    footer = []
    if busy:
        footer.append(ft.ProgressBar(value=progress))
    if tracks:
        n = len(tracks)
        k = sum(map(len, tracks.values()))
        footer.append(note(shell, tr(f"{n} parameters · {k} keys · {bake.clipped} values clipped",
                          f"{n} 个参数 · {k} 个关键帧 · {bake.clipped} 个数值触及范围限制",
                          f"{n} パラメータ · {k} キー · {bake.clipped} 値を制限")))
    if error:
        footer.append(ft.Text(error, color=palette.danger.fg, max_lines=2, selectable=True))
    footer.append(ft.Row(wrap=True, spacing=0, run_spacing=0, alignment=ft.MainAxisAlignment.END, controls=[
          ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=cancel),
          ft.TextButton(tr("Sample", "采样", "サンプリング"), key="mix-sample", disabled=busy or not mix.layers, on_click=sample),
          ft.IconButton(icon=AppIcon.DOWNLOAD, tooltip=".motion3.json", disabled=not tracks or busy, on_click=export),
          ft.FilledButton(tr("Create motion", "创建动作", "作成"), key="mix-apply", disabled=not tracks or busy, on_click=apply)]))
    if wide:
        return ft.Column(width=width, height=shell.state.layout.form_height(704), spacing=Space.SM, controls=[
            ft.Row(expand=True, vertical_alignment=ft.CrossAxisAlignment.START, spacing=Space.MD, controls=[
                ft.Column(width=left + 4, scroll=ft.ScrollMode.ADAPTIVE, controls=tools),
                ft.Column(expand=True, scroll=ft.ScrollMode.ADAPTIVE, controls=config)]),
            ft.Divider(height=1), *footer])
    return scroll_form(shell, width, [*tools[:2], *config, *tools[2:], *footer], height=750, gutter=6)


def show_live_mix(shell):
    store = shell.editor
    if not store.doc or store.state.busy or not store.doc.limits:
        return
    store.pause()
    trial = Trial(store, prefix="Mixed")
    try:
        draft = Draft(trial.doc, trial.source)
    except REFUSED as exc:
        store.refused(str(exc))
        return
    shell.page.show_dialog(ft.AlertDialog(modal=True, on_dismiss=trial.close, title=ft.Text(title()),
                                          content=component_content(MixEditor, trial, draft)))
