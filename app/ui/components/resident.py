"""Desktop-only controls shared by Settings and the placement page."""
from __future__ import annotations

import sys

import flet as ft

from ...config import app_config
from ...i18n import tr
from ...paths import is_packaged, windows_portable
from ..icons import NavIcon
from ..services.dialogs import component_content, dismiss_dialog
from ..stores.app_state import use_shell
from ..tokens import Size, Space
from .form import row


def title():
    return tr("Background playback", "桌面常驻", "バックグラウンド再生")


def controls(shell):
    store = shell.resident
    state, run = store.state, shell.page.run_task
    mac = sys.platform == "darwin"
    if state.other_manager:
        return [row(shell, state.problem, ft.TextButton(tr("Retry", "重新检测", "再試行"),
                                                       disabled=state.busy, on_click=lambda _: run(store.apply)))]

    def switch(key, label, hint):
        return row(shell, label, ft.Switch(key=key, value=app_config.get(key), disabled=state.busy,
                                          on_change=lambda e: run(store.apply, key, bool(e.control.value))), hint)

    tray = tr("menu bar", "菜单栏", "メニューバー") if mac else tr("system tray", "系统托盘", "システムトレイ")
    shortcut = "Control + Option + H" if mac else "Ctrl + Alt + H"
    manager = sys.platform == "win32" and is_packaged() and not windows_portable()
    login_hint = (tr("Enable Restore on launch to load your layout. The manager opens at login.",
                     "开启「启动时恢复」可载入布局。Windows 标准版登录时会显示管理窗口。",
                     "「起動時に復元」で配置を読み込みます。ログイン時に管理画面が開きます。") if manager else
                  tr("Enable Restore on launch on the Desktop page. With background playback on, a successful login restore hides the window.",
                     "在桌面页开启「启动时恢复」可自动载入布局。常驻开启且恢复成功后，登录时会自动隐藏主窗口。",
                     "「起動時に復元」で配置を読み込みます。常駐中はログイン時の復元に成功するとウィンドウを隠します。"))
    rows = [switch("keep_running", tr("Keep playing after closing the window", "关闭主窗口后继续播放", "閉じた後も再生"),
                   tr(f"Use the {tray} to reopen the window, manage models or quit.",
                      f"通过{tray}打开主窗口、控制角色或完全退出。", f"{tray}で再表示・操作・終了ができます。")),
            row(shell, tr("Open at login", "登录时启动", "ログイン時に起動"),
                ft.Switch(key="desktop-login", value=state.login, disabled=state.busy or bool(state.login_issue),
                          on_change=lambda e: run(store.change_login, bool(e.control.value))),
                state.login_issue or login_hint),
            switch("desktop_hotkey", tr("Show or hide all models", "全局显示或隐藏角色", "すべてのモデルを表示・非表示"),
                   tr(f"Global shortcut · {shortcut}", f"全局快捷键 · {shortcut}", f"グローバルショートカット · {shortcut}")),
            switch("pause_fullscreen", tr("Pause for fullscreen apps", "其他应用全屏时暂停", "全画面アプリで一時停止"),
                   tr("Previously paused models stay paused.", "离开全屏后，仅恢复原本在播放的角色。",
                      "元から一時停止していたモデルは再開しません。")),
            switch("battery_saver", tr("Save battery", "电池供电时节能", "バッテリー節約"),
                   tr("Limit desktop playback to 15 FPS on battery.", "桌面播放降至 15 帧/秒，接电后恢复。",
                      "バッテリー使用中はデスクトップを 15 FPS に制限します。"))]
    if state.busy:
        rows.append(row(shell, tr("Checking desktop support…", "正在检查系统支持…", "利用可能な機能を確認中…")))
        return rows
    issues = []
    if state.problem:
        issues.append(state.problem)
    else:
        if app_config.get("keep_running") and not state.status.tray:
            issues.append(tr("No tray detected. Closing the window will quit.", "未检测到托盘，关窗时将正常退出。",
                             "トレイが見つからないため、閉じると終了します。"))
        if app_config.get("desktop_hotkey") and not state.status.hotkey:
            issues.append(tr("Shortcut unavailable or in use.", "快捷键不可用或已被占用。", "ショートカットは使用できません。"))
        if app_config.get("pause_fullscreen") and state.status.fullscreen is None:
            issues.append(tr("Fullscreen detection unavailable.", "当前环境无法检测全屏应用。", "全画面を検出できません。"))
        if app_config.get("battery_saver") and state.status.battery is None:
            issues.append(tr("Power source unknown.", "无法读取供电状态。", "電源の状態が不明です。"))
    if issues:
        rows.append(row(shell, " ".join(issues), ft.TextButton(tr("Retry", "重新检测", "再試行"),
                                                              on_click=lambda _: run(store.apply))))
    if state.status.tray:
        rows.append(row(shell, tr(f"Active in the {tray}", f"已在{tray}运行", f"{tray}で実行中"),
                        ft.TextButton(tr("Quit Fuwamado", "退出 Fuwamado", "Fuwamado を終了"),
                                      key="quit-fuwamado", on_click=lambda _: run(shell.close))))
    return rows


@ft.component
def _Options():
    shell = use_shell()
    ft.use_state(shell.resident.state)
    return ft.Column(controls(shell), tight=True, spacing=Space.SM, scroll=ft.ScrollMode.AUTO)


def button(shell):
    def open_options(_e):
        shell.page.show_dialog(ft.AlertDialog(
            title=ft.Text(title()),
            content=ft.Container(width=Size.DIALOG_MAX_WIDTH,
                                 height=shell.state.layout.form_height(474 if shell.state.layout.compact else 394),
                                 content=component_content(_Options)),
            actions=[ft.FilledButton(tr("Done", "完成", "完了"), on_click=lambda _: dismiss_dialog(shell.page))]))

    return ft.IconButton(icon=NavIcon.SETTINGS.rest, key="desktop-preferences", tooltip=title(), on_click=open_options)
