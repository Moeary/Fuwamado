import json
import math
import os

"""
模型如果在加载motion时报错，可以尝试使用该脚本进行修复
"""


def prepare_playback(motion: dict) -> bool:
    """Make a private playback copy usable by Cubism, including one-key tracks."""
    curves = motion["Curves"]
    if not isinstance(curves, list) or any(not isinstance(c, dict) for c in curves):
        raise ValueError("Expected motion curves")
    order = {"Model": 0, "Parameter": 1, "PartOpacity": 2}
    grouped = sorted(curves, key=lambda c: order.get(c.get("Target"), 3))
    changed = curves != grouped
    if changed:
        curves[:] = grouped
    for curve in curves:
        points = curve["Segments"]
        if not isinstance(points, list) or len(points) < 2:
            raise ValueError("Missing motion curve points")
        if not all(type(v) in (int, float) and math.isfinite(v) for v in points):
            raise ValueError("Invalid motion curve points")
        if len(points) == 2:
            # A constant parameter still needs a segment to evaluate in the SDK.
            duration = float(motion["Meta"].get("Duration", 0))
            if not math.isfinite(duration):
                raise ValueError("Invalid motion duration")
            time, value = points
            points[:] = [0, value, 0, max(duration, time, .001), value]
            changed = True
    return changed


def recount_motion(motion: dict) -> tuple[int, int, int]:
    """
    重新计算*.motion3.json文件中curveCount, TotalSegmentCount和TotalPointCount的值
    """
    segment_count = 0
    point_count = 0
    curves = motion["Curves"]
    curve_count = len(curves)
    for curve in curves:
        segments = curve["Segments"]
        end_pos = len(segments)
        point_count += 1
        v = 2
        while v < end_pos:
            identifier = segments[v]
            if identifier == 0 or identifier == 2 or identifier == 3:
                point_count += 1
                v += 3
            elif identifier == 1:
                point_count += 3
                v += 7
            else:
                raise ValueError("unknown identifier: %r" % identifier)
            segment_count += 1
        if v != end_pos:
            raise ValueError("Incomplete motion segment")
    return curve_count, segment_count, point_count


def load_all_motion_path_from_model_dir(model_dir: str) -> list[str]:
    """导入模型文件夹中所有的motion3.json文件*路径*"""
    ls = list()
    for i in os.listdir(model_dir + "/motions"):
        ls.append(model_dir + "/motions/" + i)
    return ls


def load_motion_from_path(path: str) -> dict:
    """通过motion3.json文件的路径导入"""
    with open(path, 'r', encoding='utf-8-sig') as f:
        return json.load(f)


def copy_modify_from_motion(motion_path: str, save_root: str = "./out/motions") -> None:
    """
    加载motion3.json文件, 重新计算并修改CurveCount, TotalSegmentCount和TotalPointCount的值, 并导出新的motion3.json文件
    :param save_root: 保存位置
    :param motion_path: 原文件路径
    :return:
    """
    motion = load_motion_from_path(motion_path)
    prepare_playback(motion)
    curve_count, segment_count, point_count = recount_motion(motion)
    motion["Meta"]["CurveCount"] = curve_count
    motion["Meta"]["TotalSegmentCount"] = segment_count
    motion["Meta"]["TotalPointCount"] = point_count
    if not os.path.exists(save_root):
        os.makedirs(save_root)
    with open(os.path.join(save_root, os.path.split(motion_path)[-1]), "w", encoding="utf-8") as f:
        f.write(json.dumps(motion, indent=2, ensure_ascii=True))
