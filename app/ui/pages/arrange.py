"""A full-page timeline over the originating preview or editor."""
from __future__ import annotations

import flet as ft

from ...core.models import IMAGE
from ...i18n import tr
from .. import routes
from ..components.cast_dialog import CastPanel
from ..components.form import choice
from ..components.montage_dialog import SequenceEditor
from ..components.page_frame import message
from ..icons import AppIcon
from ..stores.app_state import use_shell
from ..theme import palette_for, text_style
from ..tokens import TYPE, Size, Space


@ft.component
def ArrangePage(host: str):
    shell = use_shell()
    layout, trial = shell.state.layout, shell.trial
    # A final notification may reach this component after the user switched players.
    # Keep the subscription and its state type tied to the mounted page.
    editor = host == routes.EDITOR
    store = shell.editor if editor else shell.viewer
    state, _ = ft.use_state(store.state)
    busy = bool(state.busy) if editor else state.exporting is not None
    back = tr("Return to editor", "返回编辑", "編集に戻る") if editor else tr("Return to preview", "返回预览", "プレビューに戻る")

    def bind():
        # A direct --open … --route arrange can arrive before the first frame.
        if (trial is None and shell.state.destination == routes.ARRANGE and shell.stage == host
                and state.phase == "ready" and state.kind != IMAGE):
            shell.arrange()

    ft.use_effect(bind, [state.phase, state.player])
    if not trial or trial.store is not store or not trial.valid():
        if state.phase == "loading":
            return ft.Container(alignment=ft.Alignment.CENTER, content=ft.ProgressRing())
        return message(shell, AppIcon.CAST, tr("Arrange", "编排", "構成"),
                       tr("Open a model on Stage to arrange its motions.", "请先在舞台打开模型，再编排动作。",
                          "ステージでモデルを開いてから構成してください。"),
                       actions=[ft.TextButton(back, on_click=lambda _e: shell.go_back()),
                                ft.FilledButton(routes.label(routes.LIBRARY), icon=AppIcon.MODEL,
                                                on_click=lambda _e: shell.enter(routes.LIBRARY))])

    mode = shell.state.arranging
    labels = {"cast": tr("Cast", "多角色", "配役"), "sequence": tr("Sequence", "动作串联", "連結")}
    tabs = choice(mode, labels, shell.arrange, disabled=busy)
    tabs.key = "arrange-tabs"
    if layout.arrangement_studio:
        for segment, icon in zip(tabs.segments, (AppIcon.CAST, AppIcon.MONTAGE), strict=True):
            segment.icon = icon
    title = tr("Arrange", "编排", "構成")
    if not layout.tight_header:
        title += f"  ·  {trial.primary.name}"
    header = ft.Container(height=Size.STAGE_BAR, padding=ft.Padding.only(right=layout.arrangement_padding),
                          content=ft.Row(spacing=Space.XS, controls=[
                              ft.IconButton(icon=ft.Icon(AppIcon.BACK, semantics_label=back), tooltip=back, key="arrange-back",
                                            on_click=lambda _e: shell.go_back(), disabled=busy),
                              ft.Text(title, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                                      style=text_style(TYPE.subtitle), tooltip=trial.primary.name),
                              tabs]))
    if mode == "cast" and trial.drafts.loading:
        panel = ft.Container(alignment=ft.Alignment.CENTER, content=ft.ProgressRing())
    elif mode == "cast":
        panel = CastPanel(trial)
    elif trial.clips:
        panel = SequenceEditor(trial)
    else:
        panel = message(shell, AppIcon.MONTAGE, tr("No timed motions", "没有可串联的动作", "長さのあるモーションがありません"),
                        tr("Use the cast tab to arrange a static pose.", "可在「多角色」里编排静态姿态。", "「配役」で静止ポーズを配置できます。"))
    extra = []
    if busy:
        progress = state.progress if editor else state.exporting
        cancel = store.cancel if editor else store.cancel_export
        extra.append(ft.Row(controls=[
            ft.ProgressBar(value=progress, expand=True),
            ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: cancel())]))
    return ft.Column(expand=True, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
        header, ft.Divider(height=1, color=palette_for(shell.page).outline_variant),
        ft.Container(expand=True, disabled=busy, padding=layout.arrangement_padding,
                     key=f"{mode}-{shell.state.arrangement_id}", content=panel),
        *extra])
