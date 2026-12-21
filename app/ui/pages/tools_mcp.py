"""The MCP server: an AI assistant reads models and writes animations for what they already bind."""
from __future__ import annotations

import flet as ft

from ...i18n import tr
from ..components.form import badge, card, choice, note, number_input, path_input
from ..icons import AppIcon
from ..stores.app_state import use_shell
from ..stores.mcp import FAILED, HTTP, RUNNING, STARTING, STDIO, STOPPED, STOPPING
from ..theme import palette_for, text_style
from ..tokens import TYPE, Size, Space


@ft.component
def McpTool():
    shell = use_shell()
    store, tooling, run = shell.tools.mcp, shell.tooling, shell.page.run_task
    state, _ = ft.use_state(store.state)
    active, http = store.active, state.transport == HTTP
    status = {STOPPED: (tr("Stopped", "未启动", "停止中"), "info"), STARTING: (tr("Starting…", "正在启动…", "起動中…"), "info"),
              RUNNING: (tr("Running", "运行中", "実行中"), "success"), STOPPING: (tr("Stopping…", "正在停止…", "停止処理中…"), "info"),
              FAILED: (tr("Failed", "启动失败", "失敗"), "error")}[state.phase]
    parts: list[ft.Control] = [
        note(shell, tr("An assistant that speaks MCP can inspect a Live2D or Spine model and write motions for it into the folder below. The originals are never changed.",
                       "支持 MCP 的 AI 助手可读取 Live2D / Spine 模型，并为已有绑定编写动画，结果写入下方文件夹；原模型不会改动。",
                       "MCP 対応の AI が Live2D / Spine モデルを読み、動きを作成して下のフォルダーに保存します。元のモデルは変更されません。")),
        choice(state.transport, {HTTP: tr("Local HTTP", "本地 HTTP", "ローカル HTTP"), STDIO: tr("Started by the client (stdio)", "由客户端启动 (stdio)", "クライアントが起動 (stdio)")},
               store.set_transport, disabled=active),
        ft.Text(tr("Folder for results", "输出工作区", "出力フォルダー"), style=text_style(TYPE.label)),
        path_input(shell, state.workspace, store.set_workspace, lambda: run(tooling.pick_workspace), disabled=active,
                   on_reveal=lambda: run(shell.reveal, state.workspace))]
    if http:
        parts.append(ft.Row(wrap=True, spacing=Space.MD, vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=[
            number_input(shell, tr("Port", "端口", "ポート"), state.port, store.set_port, digits=0, disabled=active, width=110),
            badge(shell, *status),
            ft.OutlinedButton(tr("Stop", "停止", "停止"), icon=AppIcon.STOP, disabled=state.phase == STOPPING, on_click=lambda _e: run(store.stop)) if active else
            ft.FilledButton(tr("Start", "启动服务", "起動"), icon=AppIcon.START, on_click=lambda _e: run(store.start))]))
        if state.phase == RUNNING:
            parts.append(ft.Row(spacing=Space.XS, controls=[
                ft.Text(store.endpoint, selectable=True, style=text_style(TYPE.body)),
                ft.IconButton(icon=AppIcon.COPY, icon_size=Size.ICON, tooltip=tr("Copy the address", "复制地址", "アドレスをコピー"), on_click=lambda _e: run(tooling.copy, store.endpoint))]))
        parts.append(note(shell, tr("Only this computer can reach it. It ends with the app.", "仅本机可访问，随软件退出而停止。", "このコンピューターからのみ接続でき、アプリの終了と同時に停止します。")))
        if state.error:
            parts.append(ft.Text(state.error, selectable=True, style=text_style(TYPE.meta, color=palette_for(shell.page).danger.fg)))
    else:
        parts.append(note(shell, tr("Put the configuration into the client; it starts the server itself.", "将配置填入客户端，由客户端自行启动服务。", "設定をクライアントに登録すると、必要なときに起動されます。")))
    parts.append(ft.Row(wrap=True, controls=[
        ft.FilledTonalButton(tr("Copy the configuration", "复制配置", "設定をコピー"), icon=AppIcon.COPY, on_click=lambda _e: run(tooling.copy_config)),
        ft.OutlinedButton(tr("Guide for the assistant", "AI 使用指南", "AI 向けガイド"), icon=AppIcon.GUIDE, on_click=lambda _e: run(tooling.show_guide))]))
    cards = [card(shell, parts)]
    if state.log:
        cards.append(card(shell, [ft.Text(tr("Log", "日志", "ログ"), style=text_style(TYPE.label)),
                                  note(shell, "\n".join(state.log[-40:]), selectable=True)]))
    return ft.ListView(expand=True, spacing=Space.MD, controls=[
        ft.Container(alignment=ft.Alignment.TOP_LEFT, content=ft.Container(width=Size.FORM_MAX_WIDTH, content=ft.Column(tight=True, spacing=Space.MD, controls=cards)))])
