"""A short-lived access link. Only reveal the QR code in a dialog the user opened."""
from __future__ import annotations

import flet as ft

from ...i18n import tr
from ..icons import AppIcon
from ..services.dialogs import dismiss_dialog
from ..tokens import Space
from .form import note, row


def show_code(shell):
    phone, page = shell.phone, shell.page
    if not phone.state.running:
        return

    def stop(_event):
        dismiss_dialog(page)
        page.run_task(phone.stop)

    page.show_dialog(ft.AlertDialog(
        title=ft.Text(tr("Scan on the same Wi-Fi", "请用同一局域网的手机扫码", "同じ Wi-Fi でスキャン")),
        content=ft.Column(tight=True, width=350, scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                          spacing=Space.SM, controls=[
                              ft.Image(src=phone.qr(), width=258, height=258, fit=ft.BoxFit.CONTAIN),
                              note(shell, phone.url.split("?")[0], selectable=True),
                              note(shell, tr("Keep the code private. Anyone with this link can use the phone library until you stop the service.",
                                             "请勿分享二维码。持有链接的设备可访问手机资源库，停止连接后链接失效。",
                                             "コードは非公開にしてください。停止するまでリンクを持つ人はモバイルのライブラリを利用できます。"))]),
        actions=[ft.TextButton(tr("Stop", "停止连接", "停止"), on_click=stop),
                 ft.TextButton(tr("Copy link", "复制链接", "リンクをコピー"), icon=AppIcon.COPY,
                               on_click=lambda _e: page.run_task(shell.tooling.copy, phone.url)),
                 ft.FilledButton(tr("Done", "完成", "完了"), on_click=lambda _e: dismiss_dialog(page))]))


def phone_row(shell) -> ft.Control:
    store, run = shell.phone, shell.page.run_task
    state = store.state

    async def start():
        if await store.start():
            show_code(shell)

    controls = ft.Row(tight=True, spacing=Space.XS, controls=[
        ft.OutlinedButton(tr("QR code", "查看二维码", "QR コード"), icon=AppIcon.QR, on_click=lambda _e: show_code(shell)),
        ft.IconButton(icon=AppIcon.STOP, tooltip=tr("Stop", "停止连接", "停止"), on_click=lambda _e: run(store.stop))
    ]) if state.running else ft.OutlinedButton(
        tr("Start", "开启连接", "開始"), icon=AppIcon.QR, disabled=state.busy, on_click=lambda _e: run(start))
    return row(shell, tr("Phone access is on", "手机连接已开启", "スマートフォン接続中") if state.running else
               tr("Connect a phone", "连接手机", "スマートフォン接続"), controls,
               tr("Use only on a trusted LAN. Traffic is unencrypted. Files you upload stay in a separate library on this computer.",
                  "仅用于可信局域网，传输未加密。手机上传的文件保存在本机的独立资源库，不共享桌面资源库。",
                  "信頼できる LAN 専用です。通信は暗号化されません。ファイルはこの PC の独立したライブラリに保存されます。"))
