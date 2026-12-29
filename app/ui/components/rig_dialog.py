"""Stage a structural change, then apply it as a single reversible editor step."""
from __future__ import annotations

import io

import flet as ft

from ...core.spine_rig import Rig, constraints
from ...i18n import tr
from ..icons import AppIcon
from ..services import pictures
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..stores.jobs import REFUSED
from ..stores.tasks import MOTION
from ..theme import palette_for
from ..tokens import Radius, Space
from .form import note, scroll_form, text_input
from .stage_panel import stage_dialog


def title():
    return tr("Edit rig", "编辑骨架", "リグを編集")


def button(shell):
    return ft.IconButton(key="edit-rig", icon=AppIcon.BONE, tooltip=title(), on_click=lambda _e: show_rig(shell))


def _unique(name, rows):
    index = 1
    while f"{name}{index}" in rows:
        index += 1
    return f"{name}{index}"


class RigTrial:
    def __init__(self, store):
        doc = store.doc
        self.doc, self.revision = doc, store.state.revision
        self.previewed = self.closed = False
        self.generation = 0
        self.data = doc.session.document
        self.bones = {b["name"]: b for b in self.data["bones"]}
        self.slots = {s["name"]: s for s in self.data.get("slots", ())}
        self.iks = {c["name"]: c for k, c in constraints(self.data) if k == "ik"}
        self.regions = {r["name"]: r for r in doc.session.atlas_regions()}
        self.thumbs = {}
        self.bone = doc.selected_bone() or next(iter(self.bones))
        self.slot = doc.state.name if doc.state.kind == "slot" else next(iter(self.slots), "")
        ref = doc.state.constraint
        self.ik = ref.name if ref and ref.kind == "ik" else next(iter(self.iks), "")
        self.kind = "ik" if ref and ref.kind == "ik" else "slot" if doc.state.kind == "slot" else "bone"

    def current(self, store):
        return not self.closed and self.doc is store.doc and store.state.revision == self.revision

    def discard(self, store):
        self.generation += 1
        if self.previewed and self.current(store):
            self.doc.preview_rig()
        self.previewed = False

    def defaults(self, mode):
        bone = self.bones[self.bone]
        slot = self.slots.get(self.slot, {})
        current = dict(bone=self.bone, slot=self.slot, ik=self.ik)[self.kind]
        name = {"bone": _unique("bone", self.bones), "slot": _unique("slot", self.slots), "ik": _unique("ik", self.iks),
                "rename": current}.get(mode, "")
        return dict(mode=mode, name=name, kind=self.kind, bone=self.bone, slot=self.slot, ik=self.ik,
                    x=str(bone.get("length", 0)), y="0", rotation="0", length="50",
                    target=next(iter(self.bones)), two=False, mix="1", positive=True, preserve=True, confirm=False,
                    parent=bone.get("parent") or next(iter(self.bones)), region="", skin="default", attachment="",
                    blend=slot.get("blend", "normal") if mode == "bind" else "normal", select=True)

    def thumbnail(self, key):
        if key not in self.thumbs:
            image = self.doc.region_image(self.regions[key])
            image.thumbnail((280, 110))
            output = io.BytesIO()
            image.save(output, "PNG")
            if len(self.thumbs) >= 16:
                self.thumbs.pop(next(iter(self.thumbs)))
            self.thumbs[key] = output.getvalue()
        return self.thumbs[key]

    def build(self, values):
        rig = Rig(self.doc.session)
        f = values
        name, bone, slot, mode = f["name"], f["bone"], f["slot"], f["mode"]
        if mode == "bone":
            rig.add_bone(name, bone, x=float(f["x"]), y=float(f["y"]), rotation=float(f["rotation"]), length=float(f["length"]))
        elif mode == "slot":
            rig.add_slot(name, bone, region=f["region"], attachment=f["attachment"], skin=f["skin"], blend=f["blend"])
        elif mode == "attach":
            rig.attach(slot, f["region"], attachment=f["attachment"], skin=f["skin"], select=f["select"])
        elif mode == "rename":
            rig.rename(f["kind"], f[f["kind"]], name)
        elif mode == "parent":
            rig.reparent(bone, f["parent"], preserve=f["preserve"])
        elif mode == "bind":
            rig.bind(slot, bone, f["blend"])
        elif mode == "ik":
            rig.add_ik(name, bone, f["target"], two=f["two"], positive=f["positive"], mix=float(f["mix"]))
        elif mode == "remove" and f["confirm"]:
            rig.remove(f["kind"], f[f["kind"]])
        else:
            raise ValueError(tr("Confirm removal first.", "请先勾选确认移除。", "削除を確認してください。"))
        return rig


@ft.component
def RigPanel(trial):
    shell = use_shell()
    store, layout, palette = shell.editor, shell.state.layout, palette_for(shell.page)
    values, update = ft.use_state(trial.defaults("bone"))
    error, report = ft.use_state("")
    snapshot, show = ft.use_state(None)
    if not trial.current(store):
        return ft.Container()
    width = layout.dialog_width(376)
    mode = values["mode"]
    half = (width - Space.SM) / 2
    kinds = {"bone": tr("Bone", "骨骼", "ボーン")}
    if trial.slots:
        kinds["slot"] = tr("Slot", "插槽", "スロット")
    if trial.iks:
        kinds["ik"] = "IK"
    modes = {"bone": tr("Add child bone", "添加子骨骼", "子ボーンを追加"),
             "slot": tr("Add slot", "添加插槽", "スロットを追加"),
             "ik": tr("Add IK constraint", "添加 IK 约束", "IK を追加"),
             "rename": tr("Rename", "重命名", "名前を変更"),
             "parent": tr("Change parent", "更换父骨骼", "親を変更")}
    if trial.slots:
        modes.update(attach=tr("Attach atlas region", "绑定图集图片", "画像を追加"),
                     bind=tr("Slot bone and blending", "插槽绑定与混合", "スロットのバインドと合成"))
    modes["remove"] = tr("Remove", "移除", "削除")

    def change(key, value):
        trial.discard(store)
        show(None)
        report("")
        row = dict(values, confirm=False)
        row[key] = value
        if key == "mode":
            row = trial.defaults(value)
        elif mode == "rename" and key in ("kind", "bone", "slot", "ik"):
            row["name"] = row[row["kind"]]
        elif key == "bone" and mode == "bone":
            row["x"] = str(trial.bones[value].get("length", 0))
        elif key == "bone" and mode == "parent":
            row["parent"] = trial.bones[value].get("parent") or next(iter(trial.bones))
        elif key == "slot" and mode == "bind":
            data = trial.slots[value]
            row.update(bone=data["bone"], blend=data.get("blend", "normal"))
        update(row)

    def menu(field, label, options, *, search=True):
        options = {k: k for k in options} if search else options
        return ft.Dropdown(key="rig-" + field, dense=True, width=width, label=label, value=values[field] or None,
                           menu_height=270, enable_filter=search, editable=search,
                           options=[ft.DropdownOption(key=k, text=v) for k, v in options.items()],
                           on_select=lambda e: change(field, e.control.value))

    def check(field, label):
        return ft.Checkbox(key="rig-" + field, value=values[field], label=label, on_change=lambda e: change(field, e.control.value))

    def text(field, label, size=None):
        return text_input(shell, label, values[field], key=f"rig-{field}-{mode}", width=size or width,
                          on_change=lambda value: change(field, value))

    async def capture(generation):
        player = store.player
        try:
            await player.flush()
            image = await player.capture()
            picture = pictures.export_preview(image.crop(image.getbbox()) if image.getbbox() else image, 780)
            if trial.current(store) and generation == trial.generation:
                show(picture)
        except REFUSED as exc:
            if trial.current(store) and generation == trial.generation:
                report(str(exc))

    def execute(preview):
        if not trial.current(store):
            return
        if preview and trial.previewed:
            trial.discard(store)
            show(None)
            report("")
            return
        try:
            rig = trial.build(values)
            if preview:
                trial.previewed = True
                trial.doc.preview_rig(rig)
                trial.generation += 1
                if layout.compact:
                    shell.page.run_task(capture, trial.generation)
                show(b"")
                report("")
                return
            trial.doc.apply_rig(rig)
            trial.closed = True
            store.set_task(MOTION)
            store.changed()
            shell.dismiss_dialog()
        except REFUSED as exc:
            report(str(exc))

    def dismiss(_e):
        trial.discard(store)
        trial.closed = True
        shell.dismiss_dialog()

    body = [menu("mode", tr("Operation", "操作", "操作"), modes, search=False)]
    if mode in ("rename", "remove"):
        body.append(menu("kind", tr("Type", "对象类型", "種類"), kinds, search=False))
        kind = values["kind"]
        body.append(menu(kind, kinds[kind], {"bone": trial.bones, "slot": trial.slots, "ik": trial.iks}[kind]))
    if mode in ("attach", "bind"):
        body.append(menu("slot", kinds["slot"], trial.slots))
    if mode in ("bone", "parent", "slot", "ik", "bind"):
        label = tr("Parent", "父骨骼", "親ボーン") if mode == "bone" else tr("Tip bone", "末端骨骼", "先端ボーン") if mode == "ik" else kinds["bone"]
        body.append(menu("bone", label, trial.bones))
    if mode in ("rename", "ik", "bone", "slot"):
        body.append(text("name", tr("New name", "新名称", "新しい名前")))
    if mode == "bone":
        body.extend([ft.Row(spacing=Space.SM, controls=[text("x", "X", half), text("y", "Y", half)]),
                     ft.Row(spacing=Space.SM, controls=[text("length", tr("Length", "长度", "長さ"), half),
                                                       text("rotation", tr("Angle (°)", "角度 (°)", "回転 (°)"), half)]),
                     note(shell, tr("Relative to the parent. X starts at its tip.", "坐标相对于父骨骼，默认从父骨骼末端起笔。",
                                    "親ボーンのローカル座標。初期位置は親の先端です。"))])
    if mode == "parent":
        body.extend([menu("parent", tr("New parent", "新父骨骼", "新しい親"), trial.bones),
                     check("preserve", tr("Keep setup position", "保持初始位置", "セットアップ位置を維持")),
                     note(shell, tr("Uses the setup transform before constraints. Existing keys stay local to the new parent.",
                                    "按约束应用前的初始变换换算。原动作仍使用局部坐标，换父后姿势可能变化。",
                                    "制約適用前のセットアップを維持します。既存のキーは新しい親のローカル座標になります。"))])
    if mode == "rename":
        body.append(note(shell, tr("Updates references throughout the skeleton, skins and motions.",
                                   "同步更新骨架、皮肤和所有动作中的引用。", "スケルトン・スキン・アニメーションの参照を更新します。")))
    if mode == "ik":
        body.extend([menu("target", tr("Target bone", "目标骨骼", "ターゲット"), trial.bones),
                     text("mix", tr("Mix (0–1)", "混合 (0–1)", "ミックス (0–1)")),
                     check("two", tr("Two bones (include parent)", "双骨骼（包含父骨骼）", "親を含む 2 ボーン")),
                     check("positive", tr("Bend positive", "正向弯曲", "正方向に曲げる")),
                     note(shell, tr("Pick a target outside this branch.", "请选择本分支以外的目标。", "枝の外のターゲットを選択します。"))])
    if mode in ("slot", "bind"):
        body.append(menu("blend", tr("Blend", "混合方式", "ブレンド"),
                         dict(normal=tr("Normal", "正常", "通常"), additive=tr("Add", "叠加", "加算"),
                              multiply=tr("Multiply", "正片叠底", "乗算"), screen=tr("Screen", "滤色", "スクリーン")), search=False))
    if mode in ("slot", "attach"):
        label = tr("Region (optional)", "图片（可选）", "画像（任意）") if mode == "slot" else tr("Region", "图片", "画像")
        body.append(menu("region", label, trial.regions))
        if key := values["region"]:
            try:
                body.append(ft.Container(height=76, width=width, alignment=ft.Alignment.CENTER, bgcolor=palette.lowest,
                                         border_radius=Radius.CONTROL, content=ft.Image(src=trial.thumbnail(key), fit=ft.BoxFit.CONTAIN)))
            except REFUSED as exc:
                body.append(note(shell, str(exc)))
            body.extend([menu("skin", tr("Skin", "皮肤", "スキン"), dict.fromkeys(("default", *trial.doc.session.skin_names))),
                         text("attachment", tr("Attachment name (optional)", "附件名称（可选）", "アタッチメント名（任意）"))])
            if mode == "attach":
                body.append(check("select", tr("Use in setup pose", "设为初始附件", "セットアップで使用")))
    if mode == "remove":
        body.extend([note(shell, tr("Slots include their attachments in every skin. Remove dependent tracks and links first.",
                                    "移除插槽会同时移除各皮肤下的附件。请先解除被引用的轨道或关联。",
                                    "スロットの全スキンの画像も削除します。依存するトラックやリンクを先に解除してください。")),
                     check("confirm", tr("Remove this item", "确认移除此项", "削除を確認"))])
    height = {"bone": 356, "rename": 338, "slot": 346, "parent": 352, "ik": 448, "bind": 332, "remove": 355}.get(mode, 272)
    if mode in ("slot", "attach") and values["region"]:
        height += 205
    if layout.compact and snapshot is not None:
        height = min(layout.form_height(520), 520)
        body = [ft.Container(height=max(82, height - 72), width=width, border_radius=Radius.CONTROL,
                             alignment=ft.Alignment.CENTER, bgcolor=palette.lowest,
                             clip_behavior=ft.ClipBehavior.HARD_EDGE,
                             content=ft.InteractiveViewer(min_scale=1, max_scale=15, width=width, height=max(82, height - 72),
                                      content=ft.Image(src=snapshot, key="rig-stage", fit=ft.BoxFit.CONTAIN))
                             if snapshot else ft.ProgressRing())]
    if error:
        height += 52
        body.append(ft.Text(error, color=palette.danger.fg))
    body.append(ft.Row(wrap=True, spacing=0, alignment=ft.MainAxisAlignment.END, controls=[
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), key="rig-cancel", on_click=dismiss),
        ft.TextButton(tr("Try", "试用", "試す") if snapshot is None else tr("Back", "返回", "戻る"),
                      key="rig-try", on_click=lambda _e: execute(True)),
        ft.FilledButton(tr("Apply", "应用", "適用"), key="rig-apply", on_click=lambda _e: execute(False),
                        disabled=mode == "remove" and not values["confirm"])]))
    return scroll_form(shell, width, body, height=height)


def show_rig(shell):
    store = shell.editor
    if not store.doc or store.state.busy:
        return
    store.pause()
    store.doc.mesh.close()
    store.doc.art.close()
    trial = RigTrial(store)
    shell.page.show_dialog(stage_dialog(shell, modal=True, title=ft.Text(title()),
                           on_dismiss=lambda _e: trial.discard(store), content=component_content(RigPanel, trial)))
