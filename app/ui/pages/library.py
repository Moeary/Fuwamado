"""The library: every model of the added folders and copies, filtered and sorted."""
from __future__ import annotations

import flet as ft

from ... import edition
from ...core.models import LIVE2D, SPINE
from ...core.runtimes import demo_model
from ...i18n import tr
from ...paths import ROOT
from ...presentation import library_view
from .. import routes
from ..components.model_card import ASPECT, LINKED, MISSING, SOURCES, model_card, source_label
from ..components.page_frame import message, page_frame
from ..icons import AppIcon, StateIcon
from ..services import pictures
from ..stores.app_state import use_shell
from ..stores.extract import FILES, WORKSHOP
from ..stores.tools import CONVERT, MOD, PSD
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space

# ── search and filters ───────────────────────────────────────────────────────


def _picker(shell, *, key: str, icon, tooltip: str, options: dict[str, str], value: str, on_change) -> ft.Control:
    """One of a few values as a menu; colored while it narrows the list."""
    palette = palette_for(shell.page)
    on = value != library_view.ALL
    color = palette.on_primary_container if on else palette.on_surface_variant
    return ft.PopupMenuButton(
        key=key, tooltip=tooltip,
        items=[ft.PopupMenuItem(content=label, checked=v == value, on_click=lambda _e, v=v: on_change(v)) for v, label in options.items()],
        content=ft.Container(
            height=Size.ROW_DESKTOP, border_radius=Radius.CONTROL, bgcolor=palette.primary_container if on else palette.field,
            padding=ft.Padding.only(left=Space.MD, right=Space.XS),
            content=ft.Row(tight=True, spacing=Space.XS, controls=[
                ft.Icon(icon, size=Size.ICON_SM, color=color),
                ft.Text(options[value], style=text_style(TYPE.label, color=color), max_lines=1),
                ft.Icon(AppIcon.DROP_DOWN, size=Size.ICON, color=color)])))


def _kinds(shell, *, segments: bool) -> ft.Control:
    store = shell.library
    kind = store.state.query.kind
    options = {k: library_view.kind_label(k) for k in (library_view.ALL, LIVE2D, SPINE)}
    if not segments:
        return _picker(shell, key="kind", icon=AppIcon.MODEL, tooltip=tr("Format", "格式", "形式"), options=options, value=kind,
                       on_change=lambda v: store.filter(kind=v))
    return ft.SegmentedButton(
        selected=[kind], show_selected_icon=False,
        segments=[ft.Segment(value=k, label=label) for k, label in options.items()],
        on_change=lambda e: store.filter(kind=next(iter(e.control.selected), library_view.ALL)))


def _sources(shell) -> list[ft.Control]:
    """Only the sources there are; nothing to choose where all models have the same one."""
    store = shell.library
    value = store.state.query.storage
    present = {e.storage for e in store.state.entries}
    if any(e.missing for e in store.state.entries):
        present.add(MISSING)
    if len(present) < 2 and value == library_view.ALL:
        return []
    options = {library_view.ALL: tr("All sources", "全部来源", "すべての保存元"),
               **{s: source_label(s) for s in SOURCES if s in present or s == value}}
    return [_picker(shell, key="source", icon=AppIcon.FOLDER, tooltip=tr("Source", "来源", "保存元"), options=options, value=value,
                    on_change=lambda v: store.filter(storage=v))]


def _filters(shell, status: ft.Control) -> ft.Control:
    """Arranged by width only: a keyboard that takes height must not mount the search field again."""
    store = shell.library
    query = store.state.query
    layout = shell.state.layout
    roomy = layout.action_labels
    search = ft.TextField(
        value=query.text, width=Size.SEARCH_FIELD if roomy else None, expand=None if roomy else True, dense=True,
        prefix_icon=AppIcon.SEARCH, key="search",
        hint_text=tr("Search names and tags", "搜索名称或标签", "名前・タグを検索"),
        tooltip=tr("Names, original names, tags and folders", "可搜索名称、原名、标签与文件夹", "名前・元の名前・タグ・フォルダーを検索"),
        on_change=lambda e: store.filter(text=e.control.value or ""))
    buttons = [
        ft.IconButton(
            icon=ft.Icon(StateIcon.FAVORITE.pick(query.favorites), semantics_label=tr("Favorites only", "只看收藏", "お気に入りのみ")),
            selected=query.favorites,
            icon_color=palette_for(shell.page).danger.fg if query.favorites else None,
            tooltip=tr("Favorites only", "只看收藏", "お気に入りのみ"),
            on_click=lambda _e: store.filter(favorites=not query.favorites),
        ),
        ft.PopupMenuButton(
            icon=ft.Icon(AppIcon.SORT, semantics_label=tr("Sort", "排序", "並べ替え")), tooltip=tr("Sort", "排序", "並べ替え"),
            items=[ft.PopupMenuItem(content=library_view.sort_label(s), checked=s == query.sort,
                                    on_click=lambda _e, s=s: store.filter(sort=s)) for s in library_view.SORTS],
        ),
    ]
    if layout.compact:
        return ft.Column(tight=True, spacing=Space.SM, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
            ft.Row(spacing=Space.XS, controls=[search, *buttons]),
            ft.Row(spacing=Space.SM, scroll=ft.ScrollMode.AUTO, controls=[_kinds(shell, segments=True), *_sources(shell)])])
    return ft.Row(spacing=Space.SM, controls=[
        search, _kinds(shell, segments=layout.wide_page), *_sources(shell), *buttons, *([status] if roomy else [])])


# ── adding and opening ───────────────────────────────────────────────────────


def _import_menu(shell, *, icon_only: bool, empty: bool = False) -> ft.Control:
    """Copies, and what is not a model yet. An empty library shows the first ones on the page itself."""
    def item(text: str, icon, action, *args) -> ft.PopupMenuItem:
        return ft.PopupMenuItem(content=text, icon=icon, on_click=lambda _e: action(*args))

    run = shell.page.run_task
    items = []
    if not empty:
        if model := demo_model():
            items.append(item(tr("Play Lumi", "试播 Lumi", "Lumi を再生"), AppIcon.START, run, shell.open_model, model))
        if not edition.remote():
            items += [item(tr("Copy files into the library…", "复制文件入库…", "ファイルをライブラリにコピー…"), AppIcon.COPY_FILES,
                           run, shell.copy_models),
                      item(tr("Copy a folder into the library…", "复制文件夹入库…", "フォルダーをライブラリにコピー…"), AppIcon.COPY_FOLDER,
                           run, shell.copy_models, True),
                      ft.PopupMenuItem()]
    if edition.android_wallpaper():
        items.append(item(tr("Live wallpaper · Live2D / Spine…", "动态壁纸 · Live2D / Spine…", "ライブ壁紙 · Live2D / Spine…"),
                          AppIcon.BACKDROP, run, shell.editing.wallpaper))
    packs = (tr("Extract LPK or WPK…", "解包 LPK 或 WPK…", "LPK・WPK を展開…") if edition.in_browser()
             else tr("Packages and Unity files…", "资源包与 Unity 文件…", "パッケージ・Unity ファイル…"))
    items.append(item(packs, AppIcon.PACKAGE, shell.show_extract, FILES))
    if not edition.remote():  # Steam is on the user's computer
        items.append(item(tr("Steam Workshop…", "Steam 创意工坊…", "Steam ワークショップ…"), AppIcon.WORKSHOP, shell.show_extract, WORKSHOP))
    items += [ft.PopupMenuItem(),
              item(tr("Convert Spine versions…", "批量转换 Spine 版本…", "Spine のバージョンを一括変換…"), AppIcon.CONVERT, shell.show_tool, CONVERT),
              item(tr("Write PSDs back…", "批量回写 PSD…", "PSD を書き戻す…"), AppIcon.LAYERS, shell.show_tool, PSD),
              item(tr("ViewerEX click-to-change projects…", "ViewerEX 换装工程…", "ViewerEX 着せ替え…"), AppIcon.WARDROBE, shell.show_tool, MOD)]
    if not shell.state.placing and not shell.state.layout.action_labels:
        items.extend([ft.PopupMenuItem(), item(tr("Recovery points", "恢复点", "復元ポイント"), AppIcon.HISTORY,
                                               run, shell.editing.recover)])
    color = palette_for(shell.page).primary
    tooltip = tr("Import and convert", "导入与转换", "読み込みと変換")
    if icon_only:
        return ft.PopupMenuButton(icon=ft.Icon(AppIcon.IMPORT, semantics_label=tooltip), icon_color=color, items=items, tooltip=tooltip)
    return ft.PopupMenuButton(items=items, tooltip=tooltip, content=ft.Container(
        padding=ft.Padding.symmetric(horizontal=Space.MD, vertical=Space.SM), content=ft.Row(tight=True, spacing=Space.SM, controls=[
            ft.Icon(AppIcon.IMPORT, size=Size.ICON, color=color),
            ft.Text(tr("Import", "导入", "読み込み"), style=text_style(TYPE.label, color=color))])))


def _add_label() -> str:
    return tr("Add ZIP", "添加 ZIP", "ZIP を追加") if edition.android() else tr("Add folder", "添加文件夹", "フォルダーを追加")


def _open_actions(shell, *, icons: bool) -> list[ft.Control]:
    run = shell.page.run_task
    add, open_file = _add_label(), tr("Open file", "打开文件", "ファイルを開く")
    menu = _import_menu(shell, icon_only=icons)
    if icons:
        color = palette_for(shell.page).primary
        return [menu,
                ft.IconButton(icon=ft.Icon(AppIcon.OPEN_FILE, semantics_label=open_file), icon_color=color, tooltip=open_file, on_click=lambda _e: run(shell.pick_model)),
                ft.IconButton(icon=ft.Icon(AppIcon.ADD_FOLDER, semantics_label=add), icon_color=color, tooltip=add, on_click=lambda _e: run(shell.pick_folder))]
    return [menu,
            ft.OutlinedButton(open_file, icon=AppIcon.OPEN_FILE, on_click=lambda _e: run(shell.pick_model)),
            ft.FilledButton(add, icon=AppIcon.ADD_FOLDER, on_click=lambda _e: run(shell.pick_folder))]


# ── the empty library ────────────────────────────────────────────────────────


def _choice(shell, key: str, icon, title: str, hint: str, action, *args, primary: bool = False, disabled: bool = False) -> ft.Control:
    """A whole row to press: what it does, and what becomes of the files."""
    palette, layout = palette_for(shell.page), shell.state.layout
    return ft.Container(
        key=f"start:{key}", ink=True, disabled=disabled, opacity=.5 if disabled else 1, border_radius=Radius.CONTROL,
        padding=ft.Padding.symmetric(horizontal=Space.SM, vertical=Space.MD if layout.wide_page and not layout.short else Space.SM),
        on_click=lambda _e: shell.page.run_task(action, *args),
        content=ft.Row(spacing=Space.MD, controls=[
            ft.Container(width=Size.ROW_DESKTOP, height=Size.ROW_DESKTOP, border_radius=Radius.CONTROL, alignment=ft.Alignment.CENTER,
                         bgcolor=palette.primary if primary else palette.primary_container,
                         content=ft.Icon(icon, size=Size.ICON, color=palette.on_primary if primary else palette.on_primary_container)),
            ft.Column(expand=True, tight=True, spacing=0, controls=[
                ft.Text(title, style=text_style(TYPE.card_title)),
                ft.Text(hint, style=text_style(TYPE.meta, color=palette.on_surface_variant))]),
            ft.Icon(AppIcon.NEXT, size=Size.ICON, color=palette.outline)]))


def _add_hint() -> str:
    if edition.android():
        return tr("A Spine model ZIP, kept on this device", "Spine 模型 ZIP，保存在这台设备上", "Spine モデルの ZIP をこの端末に保存")
    if edition.in_browser():
        return tr("Spine models, copied to this browser's storage", "Spine 模型，复制到本浏览器的存储中", "Spine モデルをこのブラウザーに保存")
    if edition.remote():
        return tr("Upload it, or use a shared folder of the server", "上传到服务器，或使用服务器上的共享文件夹", "アップロードするか、サーバーの共有フォルダーを使用")
    return tr("Reads your models where they are; nothing is copied", "直接读取原位置的模型，不复制文件", "元の場所から読み込み、コピーしません")


def _open_hint() -> str:
    if edition.remote() and not edition.android():
        return tr("Play a single model", "直接播放单个模型", "モデルを 1 つ再生")
    return tr("Just look; it is not added to the library", "临时查看，不加入资源库", "一時的に表示し、ライブラリには追加しません")


def _demo(shell, model, *, beside: bool) -> ft.Control:
    """The sample model as one large button: a pane beside the tasks, or a band above them."""
    palette, layout = palette_for(shell.page), shell.state.layout
    color = palette.on_primary_container
    picture = ft.Image(src=pictures.source(ROOT / "app" / "lumi.webp"), fit=ft.BoxFit.CONTAIN, gapless_playback=True)
    label = ft.Row(spacing=Space.MD, controls=[
        ft.Container(width=Size.ROW_DESKTOP, height=Size.ROW_DESKTOP, border_radius=Radius.FULL, alignment=ft.Alignment.CENTER,
                     bgcolor=palette.primary, content=ft.Icon(AppIcon.START, size=Size.ICON_LG, color=palette.on_primary)),
        ft.Column(expand=True, tight=True, spacing=0, controls=[
            ft.Text(tr("Play Lumi", "试播 Lumi", "Lumi を再生"), style=text_style(TYPE.subtitle, color=color)),
            ft.Text(tr("Built-in sample", "内置示例模型", "付属のモデル"),
                    style=text_style(TYPE.meta, color=color))])])
    if beside:  # the picture takes what the label leaves
        content: ft.Control = ft.Column(spacing=Space.SM, controls=[
            ft.Container(expand=True, alignment=ft.Alignment.CENTER, content=picture), label])
    else:  # the band grows with the label, whatever the size of the text
        content = ft.Row(spacing=Space.MD, controls=[
            ft.Container(expand=2 if layout.short else 1, height=layout.welcome_height, alignment=ft.Alignment.CENTER, content=picture),
            ft.Container(expand=3 if layout.short else 1, content=label)])
    return ft.Container(
        key="start:demo", ink=True, bgcolor=palette.primary_container, border_radius=Radius.CARD,
        padding=Space.MD if layout.short or not beside else Space.LG,
        height=layout.welcome_height if beside else None, expand=True if beside else None,
        on_click=lambda _e: shell.page.run_task(shell.open_model, model), content=content)


def _start(shell, *, notes: int = 0) -> ft.Control:
    """What a new user can do: play the sample, keep models in the library, or only look at one.

    ``notes`` is how many messages stand between the title and this.
    """
    state, layout = shell.library.state, shell.state.layout
    palette = palette_for(shell.page)
    busy = bool(state.scanning)
    tasks = [_choice(shell, "add", AppIcon.ADD_FOLDER, _add_label(), _add_hint(), shell.pick_folder, primary=True, disabled=busy)]
    if not edition.remote():
        tasks += [
            _choice(shell, "copy-files", AppIcon.COPY_FILES, tr("Copy files into the library", "复制文件入库", "ファイルをライブラリにコピー"),
                    tr("Model files, ZIP or LPK; the originals are no longer needed", "模型文件、ZIP 或 LPK，之后不依赖原文件",
                       "モデル・ZIP・LPK。元のファイルは不要になります"), shell.copy_models, disabled=busy),
            _choice(shell, "copy-folder", AppIcon.COPY_FOLDER, tr("Copy a folder into the library", "复制文件夹入库", "フォルダーをライブラリにコピー"),
                    tr("Takes only the files that belong to models", "只收取与模型相关的文件", "モデルに関係するファイルだけをコピー"),
                    shell.copy_models, True, disabled=busy)]
    tasks.append(_choice(shell, "open", AppIcon.OPEN_FILE, tr("Open file", "打开文件", "ファイルを開く"), _open_hint(), shell.pick_model))
    heading: list[ft.Control] = [ft.Text(tr("No models yet", "还没有模型", "モデルがありません"), style=text_style(TYPE.section_title_compact))]
    if state.folders and not busy:
        heading.append(ft.Text(tr("The folders you added hold no playable models.", "已添加的文件夹中没有可播放的模型。",
                                  "追加したフォルダーに再生できるモデルがありません。"),
                               style=text_style(TYPE.body, color=palette.on_surface_variant)))
    model = demo_model()
    beside = bool(model) and not layout.tight_header
    choices = ft.Column(tight=True, spacing=0, expand=True if beside else None,
                        horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
                            ft.Container(padding=ft.Padding.only(left=Space.SM, right=Space.SM, bottom=Space.SM),
                                         content=ft.Column(tight=True, spacing=Space.XS, controls=heading)), *tasks])
    content: ft.Control = choices
    if beside:
        # In the lowest windows the tasks are higher than the page: both then start at the top.
        low = layout.short and layout.compact
        content = ft.Row(spacing=Space.XXL if layout.wide_page and not layout.short else Space.LG,
                         vertical_alignment=ft.CrossAxisAlignment.START if low else ft.CrossAxisAlignment.CENTER,
                         controls=[_demo(shell, model, beside=True), choices])
    elif model:
        content = ft.Column(tight=True, spacing=Space.LG, horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                            controls=[_demo(shell, model, beside=False), choices])
    # A scrolling column fills the page and leaves its content at the top. The strut gives the row
    # the height of the page to be centered in; content that is higher makes the row grow and scroll.
    strut = ft.Container(width=0, height=max(0, layout.page_height - notes * (Size.TOUCH_TARGET + Space.MD)))
    return ft.Column(expand=True, spacing=0, scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
        ft.Container(padding=ft.Padding.only(bottom=Space.LG), content=ft.Row(
            spacing=0, vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=[
                strut, ft.Container(expand=True, alignment=ft.Alignment.CENTER, content=ft.Container(
                    width=Size.FORM_MAX_WIDTH + Size.DIALOG_MAX_WIDTH if beside else Size.DIALOG_MAX_WIDTH, content=content))]))])


# ── the page ─────────────────────────────────────────────────────────────────


def _offline(shell) -> list[ft.Control]:
    """A folder of the user's that moved or is unplugged, with the way to put it right."""
    if edition.remote() or shell.state.placing:
        return []
    lost = [r for r in shell.library.state.roots if r.offline and r.storage == LINKED and not r.archived]
    if not lost:
        return []
    palette = palette_for(shell.page)
    if len(lost) == 1:
        folder = lost[0]
        name = folder.label or folder.path
        text = tr(f"Folder not available: {name}", f"文件夹无法访问：{name}", f"フォルダーを開けません：{name}")
        button = ft.TextButton(tr("Locate", "重新定位", "場所を指定"),
                               on_click=lambda _e: shell.page.run_task(shell.relink_folder, folder.id))
    else:
        text = tr(f"{len(lost)} folders not available", f"{len(lost)} 个文件夹无法访问", f"{len(lost)} 個のフォルダーを開けません")
        button = ft.TextButton(tr("Manage", "管理", "管理"), on_click=lambda _e: shell.select(routes.SETTINGS))
    return [ft.Container(
        key="offline", bgcolor=palette.warning.bg, border_radius=Radius.CONTROL, padding=ft.Padding.only(left=Space.MD, right=Space.XS),
        tooltip="\n".join(r.path for r in lost), content=ft.Row(spacing=Space.SM, controls=[
            ft.Icon(AppIcon.OFFLINE, size=Size.ICON, color=palette.warning.fg),
            ft.Text(text, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.body)), button]))]


def _status(shell, text: str, **kwargs) -> ft.Text:
    """The count, or the folder that is read or copied now."""
    scanning = shell.library.state.scanning
    return ft.Text(tr(f"Reading {scanning}", f"正在读取 {scanning}", f"読み込み中 {scanning}") if scanning else text,
                   style=text_style(TYPE.meta, color=palette_for(shell.page).on_surface_variant), max_lines=1,
                   overflow=ft.TextOverflow.ELLIPSIS, **kwargs)


def _posters(shell, found, total: int, space) -> ft.Control:
    """The few models of a small library, in rows that share the height the page really has."""
    columns = space.columns
    cards = [model_card(shell, e, space) for e in found]
    # All of them fill every row, the first with fewer and wider ones. While a filter hides some,
    # the others keep the size of a column and do not grow with every letter typed.
    first = columns if len(found) < total else total - (space.rows - 1) * columns
    rows = [cards[:first], *(cards[i:i + columns] for i in range(first, first + (space.rows - 1) * columns, columns))]
    if len(found) < total:
        rows = [[*row, *(ft.Container(expand=True) for _ in range(columns - len(row)))] for row in rows]
    content = ft.Container(width=space.width, height=space.height, content=ft.Column(spacing=Space.LG, controls=[
        ft.Row(expand=True, spacing=Space.LG, vertical_alignment=ft.CrossAxisAlignment.STRETCH, controls=row) for row in rows]))
    margin = ft.Padding.only(bottom=Space.LG)
    if space.scroll:  # a keyboard or a low window leaves less than the smallest poster
        return ft.Column(key="models", expand=True, scroll=ft.ScrollMode.AUTO, controls=[ft.Container(padding=margin, content=content)])
    return ft.Container(key="models", expand=True, alignment=ft.Alignment.TOP_CENTER, padding=margin, content=content)


def _models(shell, found) -> ft.Control:
    """Posters for a library of a few models, else one grid whatever its length, so that showing
    more keeps the place in the list. A few results out of many stay in the grid.
    """
    store = shell.library
    query = store.state.query
    narrowed = bool(query.text.strip() or query.favorites or query.kind != library_view.ALL or query.storage != library_view.ALL)
    total = max(len(found), len(store.state.entries)) if narrowed else len(found)
    if space := shell.state.layout.posters(total, notes=len(_offline(shell))):
        return _posters(shell, found, total, space)
    shown = found[:store.state.shown]
    cards = [model_card(shell, e) for e in shown]
    if rest := len(found) - len(shown):
        cards.append(ft.Container(key="show-more", alignment=ft.Alignment.CENTER, content=ft.TextButton(
            tr(f"Show more ({rest})", f"显示更多（{rest}）", f"さらに表示（{rest}）"), on_click=lambda _e: store.show_more())))
    return ft.GridView(
        key="models", expand=True, max_extent=Size.CARD, child_aspect_ratio=ASPECT, spacing=Space.MD, run_spacing=Space.MD,
        padding=ft.Padding.only(bottom=Space.XL), controls=cards)


@ft.component
def LibraryPage():
    shell = use_shell()
    store = shell.library
    state, _ = ft.use_state(store.state)
    layout, placing = shell.state.layout, shell.state.placing
    title = tr("Library", "资源库", "ライブラリ")
    if placing:
        title = (tr("Choose for wallpaper", "为壁纸选择模型", "壁紙用モデル") if edition.android_wallpaper()
                 else tr("Choose for desktop", "为桌面选择模型", "デスクトップ用モデル"))
    if not state.loaded:
        return page_frame(shell, title, ft.Container(), back=placing)
    if state.problem:
        retry = ft.FilledButton(tr("Retry", "重新尝试", "再試行"), icon=AppIcon.RESCAN,
                                on_click=lambda _e: shell.page.run_task(store.retry))
        temporary = ft.OutlinedButton(tr("Open temporarily", "临时打开", "一時的に開く"), icon=AppIcon.OPEN_FILE,
                                      on_click=lambda _e: shell.page.run_task(shell.pick_model))
        return page_frame(shell, title, message(shell, AppIcon.ERROR,
                          tr("Cannot open library.db", "无法打开资源库 library.db", "library.db を開けません"),
                          state.problem, actions=[temporary, retry], danger=True), back=placing)
    busy = bool(state.scanning)
    actions: list[ft.Control] = []
    if (state.folders or state.roots) and not (placing and layout.tight_header):
        actions.append(ft.IconButton(icon=ft.Icon(AppIcon.RESCAN, semantics_label=tr("Scan the folders again", "重新扫描", "再スキャン")),
                                     disabled=busy, tooltip=tr("Scan the folders again", "重新扫描", "再スキャン"),
                                     on_click=lambda _e: shell.page.run_task(store.rescan)))
    if not placing and layout.action_labels:
        actions.append(ft.OutlinedButton(tr("Recovery points", "恢复点", "復元ポイント"), icon=AppIcon.HISTORY,
                                         on_click=lambda _e: shell.page.run_task(shell.editing.recover)))
    progress = ft.ProgressBar(visible=busy)
    if not state.entries:
        offline = _offline(shell)
        notes = [*offline, *([_status(shell, ""), progress] if busy else [])]
        return page_frame(shell, title, _start(shell, notes=len(offline) + busy), back=placing,
                          actions=[*actions, _import_menu(shell, icon_only=not layout.toolbar, empty=True)],
                          below=ft.Column(tight=True, spacing=Space.SM, controls=notes) if notes else None)

    found = store.visible()
    if found:
        body = _models(shell, found)
    elif busy:
        body = ft.Container()
    else:
        body = message(shell, AppIcon.SEARCH, tr("Nothing found", "没有匹配的模型", "見つかりません"), actions=[
            ft.OutlinedButton(tr("Clear filters", "清除筛选", "絞り込みを解除"), icon=AppIcon.CLEAR, on_click=lambda _e: store.filter(
                text="", kind=library_view.ALL, favorites=False, storage=library_view.ALL))])
    count = tr(f"{len(found)} model(s)", f"{len(found)} 个模型", f"{len(found)} 件")
    # With room the count ends the row of filters; on a low screen it gives way to the models.
    below = [_filters(shell, _status(shell, count, expand=True, text_align=ft.TextAlign.RIGHT)), *_offline(shell)]
    if not layout.action_labels and (busy or not layout.short):
        below.append(_status(shell, count))
    return page_frame(shell, title, body, actions=[*actions, *_open_actions(shell, icons=not layout.toolbar)],
                      below=ft.Column(tight=True, spacing=Space.SM, controls=[*below, progress]), back=placing)
