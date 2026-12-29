"""The tools available at this stage and the names the user can jump to."""
from __future__ import annotations

from dataclasses import replace
from functools import partial

from .. import edition
from ..config import app_config
from ..core.models import LIVE2D
from ..i18n import tr
from ..presentation import commands, shortcuts
from . import routes
from .components import cast_dialog, spine_create
from .components.atlas_dialog import show_pack
from .components.audio import show_audio
from .components.bake_dialog import show_bake
from .components.batch_dialog import show_batch
from .components.camera_dialog import show_camera
from .components.desktop_dialog import show_desktop
from .components.dope_sheet import show_dope_sheet
from .components.event_log import show_history
from .components.export_dialog import show_viewer_export
from .components.expression_dialog import show_expression
from .components.guides import show_guides
from .components.layer_dialog import show_layers
from .components.live_colors import show_colors
from .components.live_mix_dialog import show_live_mix
from .components.live_setup_dialog import show_setup
from .components.mixer import show_mixer
from .components.motion_dialog import show_markers, show_timing
from .components.motion_table import export_table, output_title
from .components.order_dialog import show_order
from .components.physics_dialog import show_physics
from .components.pose_library import show_poses
from .components.range_dialog import show_range
from .components.reaction_dialog import show_clicks
from .components.rig_dialog import show_rig
from .components.scene_dialog import show_scene
from .components.shortcut_list import labels
from .components.slot_dialog import show_color
from .components.voice_dialog import show_voice
from .stores.tasks import MOTION, PARTS, TEXTURES


class Catalog:
    def __init__(self, shell):
        self.shell = shell
        self.editor = shell.state.destination == routes.EDITOR
        self.store = shell.editor if self.editor else shell.viewer
        self.live = self.store.state.kind == LIVE2D
        self.player = self.store.player
        self.entries = []
        self.keys = shortcuts.table(app_config.get("shortcuts"))
        self.names = {k: v for group in labels().values() for k, v in group.items()}
        self.tools = tr("Tools", "工具", "ツール")
        self.files = tr("Export", "导出", "書き出し")
        self.motion = tr("Motion", "动作", "モーション")
        self.look = tr("Expression", "表情", "表情") if self.live else tr("Skin", "皮肤", "スキン")
        self.parameter = tr("Parameter", "参数", "パラメータ")
        self.duration = self.store.duration if self.editor else self.player.duration or 0.
        self.fps = self.store.frame_rate
        self.run = shell.page.run_task
        self.build()

    def valid(self):
        return self.player is self.store.player and self.editor == (self.shell.state.destination == routes.EDITOR)

    def add(self, key, action, label=None, extra="", *, when=True, group="", item=False):
        if when:
            shortcut = self.keys.get(key, "")
            self.entries.append(commands.Entry(key, label or self.names[key], group or self.tools, action, extra,
                                               shortcuts.pretty(shortcut) if shortcut else "", item))

    def address(self, group, key, name, action, description=""):
        self.add(group + ":" + key, action, name or key, description, group=group, item=True)

    def results(self, query, recent):
        entries = commands.search(self.entries, query, recent)
        t = commands.position(query, self.fps, self.duration)
        if t is not None:
            jump = self.store.locate
            entries.insert(0, commands.Entry("seek", f"{t:.4f} s   ·   {t * self.fps:.2f} f",
                                             tr("Seek", "跳转", "移動"), partial(jump, t)))
        return entries

    def build(self):
        shell, store, run, add = self.shell, self.store, self.run, self.add
        state = store.state
        live = self.live
        play = self.duration > 0
        motions = store.doc.animations() if self.editor else state.actions
        layers = (store.doc.state.expressions if live else store.doc.session.skin_names) if self.editor else state.skins
        if live and (reset := store.dynamics_reset()):
            add("reset_dynamics", reset, tr("Reset physics and breath", "重置物理与呼吸", "物理と呼吸をリセット"), "dynamics")
        add("change_stage", lambda: run(shell.viewing.look if self.editor else shell.viewing.edit),
            tr("Preview edits", "预览编辑结果", "編集をプレビュー") if self.editor else tr("Edit a copy", "进入编辑", "コピーを編集"))
        if self.editor:
            self.editing(play)
        else:
            add("clicks", lambda: show_clicks(shell), tr("Click reactions", "点击互动规则", "クリック設定"), "hit", when=motions)
            add("immersive", lambda: shell.viewing.set_immersive(not shell.state.immersive))
            if shell.desktop.offered():
                add("wallpaper", lambda: run(shell.desktop.put, "wallpaper"), tr("Play on wallpaper", "在壁纸层播放", "壁紙で再生"))
                add("desktop", lambda: run(shell.desktop.put), tr("Open floating window", "放到桌面（置顶）", "最前面に表示"))
                add("unpinned", lambda: run(shell.desktop.put, "desktop"), tr("Open unpinned window", "放到桌面（不置顶）", "通常のウィンドウで表示"))
                add("desktop_models", lambda: show_desktop(shell), tr("Desktop models", "桌面上的模型", "デスクトップのモデル"),
                    when=bool(shell.desktop.state.pets))
            add("event_list", lambda: show_history(shell), tr("Event history", "事件记录", "イベント履歴"))
            add("camera", lambda: store.set_camera(not state.camera_active), tr("Follow camera", "跟随镜头", "カメラに追従"),
                when=store.cameras)
        if not live:
            add("mixer", lambda: show_mixer(shell, editor=self.editor),
                tr("Spine motion mixer", "Spine 动作混合", "Spine モーション合成"), "mix 多轨 叠加", when=play)
        add("layers", lambda: show_layers(shell, editor=self.editor),
            tr("Layer expressions", "组合表情", "表情の合成") if live else tr("Layer skins", "组合皮肤", "スキンの合成"), when=layers)
        add("live_colors", lambda: show_colors(shell, editor=self.editor),
            tr("Live2D colors", "Live2D 调色", "Live2D の配色"), "multiply screen palette tint RGB 颜色 正片叠底 滤色 染色", when=live)
        add("scene", lambda: show_scene(shell, store), tr("Scene layers", "布景图层", "シーンレイヤー"), "background 前景 背景")
        add("audio", lambda: show_audio(shell, store), tr("Preview sound", "声音试听", "音声プレビュー"), "audio wav 音频",
            when=play and not edition.remote())
        add("guides", lambda: show_guides(shell, store, editor=self.editor), extra="参考图 比较 构图 guide reference")
        add("edit_range", lambda: show_range(store), extra="in out 区间 帧", when=play)
        add("jump_time", lambda: run(shell.editing.jump_time if self.editor else shell.viewing.jump_time), when=play)
        add("zoom_fit", store.fit, extra="缩放 reset")
        add("play", store.toggle_play, when=play)
        add("mirror", store.toggle_mirror if not self.editor else lambda: store.doc.set_mirrored(not store.doc.state.mirrored),
            tr("Mirror", "左右镜像", "左右反転"), "翻转 flip")
        ready = self.editor or state.exporting is None
        add("export_animation", shell.editing.export_animation if self.editor else lambda: show_viewer_export(shell),
            tr("Export animation", "导出动画", "アニメーションを書き出す"),
            "gif apng png webp webm mp4 mov prores video 视频 精灵图 序列 sprite atlas", when=ready and (play or not self.editor),
            group=self.files)
        add("create_spine", lambda: spine_create.show_create(shell), spine_create.title(), "PSD GIF APNG 逐帧 分层 创建骨架",
            group=self.files, when=self.editor)
        add("pose", shell.editing.export_pose if self.editor else lambda: run(shell.save_picture),
            tr("Current pose PNG", "当前姿态 PNG", "現在のポーズを PNG"), "截图 保存", when=ready, group=self.files)
        add("cast", lambda: cast_dialog.show_cast(shell, editor=self.editor), cast_dialog.title(),
            "编排 双人 同屏 混合 合成 多模型 構成 arrange cast composition Live2D Spine", when=ready, group=self.files)
        has_actions = any(motions) if self.editor else bool(motions)
        for sequence, key, label in (
            (True, "montage", tr("Motion sequence", "动作串联", "モーションシーケンス")),
            (False, "batch", tr("Batch export", "批量导出动作", "一括書き出し"))):
            add(key, partial(show_batch, shell, editor=self.editor, sequence=sequence), label,
                "剪辑 拼接 转场 mix sequence" if sequence else "batch", when=ready and has_actions, group=self.files)
        if self.editor:
            for index, (name, label) in enumerate(motions.items()):
                self.address(self.motion, name, label, partial(store.select_animation, name), f"#{index}")
            self.editor_items()
        else:
            for entry in state.titles:
                self.address(self.motion, str(entry.index), entry.text, partial(store.play_action, entry.index),
                             f"#{entry.index} {entry.detail}")
            if live:
                for key in self.player.info.get("parameters", {}):
                    self.address(self.parameter, key, key, partial(shell.viewing.parameter, key))
        for name in layers:
            self.address(self.look, name, name, partial(self.wear, name))

    def wear(self, name):
        if not self.editor:
            self.store.set_layers(name)
        elif self.live:
            doc = self.store.doc
            doc.set_dynamics(replace(doc.state.dynamics, expression=name))
        else:
            self.store.doc.set_skin(name)

    def panel(self, task, fn=None, *args):
        self.store.set_task(task)
        self.shell.show_panel(True)
        if fn:
            fn(*args)

    def editing(self, play):
        shell, store, run, add = self.shell, self.store, self.run, self.add
        doc, files = store.doc, shell.editing
        add("pose_library", lambda: show_poses(shell), extra="pose 姿势 混合")
        add("key_overview", lambda: self.panel(MOTION, show_dope_sheet, shell), when=play, extra="dope sheet 时间轴")
        add("motion_settings", lambda: show_timing(shell), when=play, extra="fps 变速 时长 timing")
        add("event_list", lambda: show_markers(shell), when=play, extra="markers 标记")
        add("camera", lambda: show_camera(shell), when=play, extra="pan zoom 运镜")
        add("onion", lambda: setattr(store.guides, "onion", not store.guides.onion), when=play)
        add("bake", lambda: show_bake(shell), tr("Bake effects", "烘焙效果", "効果をベイク") if self.live else
            tr("Bake mixer tracks", "烘焙混合轨道", "トラックをベイク"), when=play)
        add("trim", lambda: show_range(store, extract=True), tr("Trim a copy", "提取为新动作", "切り出して複製"),
            "trim cut 裁剪 剪辑", when=play)
        add("import_motion", lambda: run(files.import_motion), extra="import .motion3.json 跨模型 映射 重定向 retarget CSV TSV 表演 面捕 动捕")
        add("export_table", lambda: run(export_table, shell), output_title(), extra="CSV TSV 通道", when=play, group=self.files)
        add("new_animation", lambda: run(files.new_animation))
        add("copy_animation", lambda: run(files.copy_animation), when=play)
        add("save", lambda: run(files.save), group=self.files)
        add("export_model", lambda: run(files.export_model), tr("Export model", "导出模型", "モデルを書き出す"), group=self.files)
        add("export_android", lambda: run(files.export_android), files.android_title(), extra="FletAnim wallpaper 手机 动态壁纸", group=self.files)
        add("export_motion", lambda: run(files.export_motion), tr("Export motion JSON", "导出动作 JSON", "モーション JSON を書き出す"),
            extra=".motion3.json" if self.live else ".spine.json", when=play, group=self.files)
        add("record", lambda: self.panel(MOTION, store.recorder.toggle), when=play)
        add("zoom_focus", store.focus_selection)
        for i, task in enumerate((MOTION, TEXTURES, PARTS), start=1):
            add(f"tab_{i}", partial(self.panel, task))
        if self.live:
            add("live_mix", lambda: show_live_mix(shell), tr("Live2D motion mixer", "Live2D 动作混合", "Live2D モーション合成"),
                "mix 眨眼 视线 呼吸 周期 gaze blink breath", when=doc.limits)
            add("voice", lambda: show_voice(shell), tr("Voice and lip sync", "配音与口型", "音声とリップシンク"),
                "wav 口形 对嘴 lip sync 音频")
            add("expression", lambda: show_expression(shell), tr("Expression editor", "表情编辑器", "表情エディター"), ".exp3.json")
            add("physics", lambda: show_physics(shell), tr("Physics editor", "物理编辑器", "物理演算エディター"),
                ".physics3.json 头发 布料 摆动", when=doc.limits)
            add("setup", lambda: show_setup(shell), tr("Groups and interaction", "模型联动与交互", "連動と当たり判定"),
                ".pose3.json hit areas 碰撞 点击 联动")
            add("model", lambda: self.panel(MOTION, doc.select_model_track),
                tr("Model tracks", "模型联动轨道", "モデルトラック"), "opacity 透明度 eyeblink lipsync")
        else:
            add("rig", lambda: show_rig(shell), tr("Edit rig", "编辑骨架", "リグを編集"),
                "bone slot IK add bind rename reparent 重命名 新建骨骼 插槽 换父 约束 绑定")
            add("order", lambda: show_order(shell), tr("Draw order", "绘制顺序", "描画順序"),
                "层级 order 图层", when=doc.session.document.get("slots"))
            add("repack", lambda: show_pack(shell), tr("Repack atlas", "重排图集与添加图片", "アトラス再配置"),
                "atlas png 贴图 裁边 扩边 打包")
            add("psd", lambda: run(files.atlas.export_psd), tr("Export atlas PSD", "导出图集 PSD", "アトラス PSD を書き出す"),
                when=doc.session.atlas_regions(), group=self.files)
            add("color", lambda: show_color(shell, doc.state.name), tr("Slot color", "插槽颜色", "スロットカラー"),
                "透明度 opacity rgb", when=doc.state.kind == "slot")

    def editor_items(self):
        doc = self.store.doc
        if self.live:
            for key, text in doc.names.items():
                self.address(self.parameter, key, key if key == text else f"{key} · {text}", partial(self.target, "parameter", key))
            for row in doc.parts:
                key = row["id"]
                self.address(tr("Part", "部件", "パーツ"), key, key, partial(self.panel, MOTION, doc.select_part_track, key),
                             row.get("name") or "")
            for row in doc.drawables:
                key = row["id"]
                self.address("ArtMesh", key, key, partial(self.panel, PARTS, doc.select, (key,)), row.get("name") or "")
        else:
            for kind, group in (("bone", tr("Bone", "骨骼", "ボーン")), ("slot", tr("Slot", "插槽", "スロット"))):
                for row in doc.session.document.get(kind + "s", ()):
                    key = row["name"]
                    self.address(group, key, key, partial(self.target, kind, key), kind)
            for ref in doc.constraints:
                title = " · ".join(filter(None, (ref.kind, ref.name, ref.property)))
                self.address(tr("Constraint", "约束", "コンストレイント"), title, title, partial(self.panel, MOTION, doc.select_constraint, ref))
            for region in doc.session.atlas_regions():
                self.address(tr("Region", "图集区域", "領域"), doc.region_key(region), region["name"],
                             partial(self.target, "region", doc.region_key(region)), "atlas")

    def target(self, kind, key):
        doc = self.store.doc
        self.panel({"slot": PARTS, "region": TEXTURES}.get(kind, MOTION))
        if kind == "parameter":
            doc.state.only_manual = doc.state.only_keyed = doc.state.only_related = False
            doc.search_parameters("")
            doc.select_parameter(key)
        else:
            doc.state.atlas_search = doc.state.search = ""
            doc.select(kind, key)
            if kind == "bone":
                doc.reveal(key)
            else:
                doc.state.reveal += 1
