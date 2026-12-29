"""Offline performance tables, calibrated suggestions and editable round trips."""
import math
import tempfile
import unittest
from pathlib import Path

from isolation import isolate

isolate()

from studio.test_live2d_editor_session import make_model
from test_sequences import numbered

from app.core.models import LIVE2D
from app.core.motion_files import SourceFileError, attach
from app.core.motion_table import Table, write
from app.presentation import retarget
from app.presentation.motion_table import Options, authored, output_times, prepare
from app.presentation.retarget import Address, Link, Rig
from app.studio.editor_session import SpineEditorSession
from app.studio.live2d_editor_session import Live2DEditorSession


def param(name):
    return Address(name, "Parameter")


class TablesTest(unittest.TestCase):
    def test_irregular_rows_missing_channels_and_fractional_endpoints(self):
        table = Table.parse("test", "time_ms;JawOpen;Empty;HeadYaw\n230;0;;\n300;;;0,3\n410;1;;0,5\n960;0,2;;")
        self.assertEqual((table.missing, table.ignored), (3, 1))
        take = prepare(table, Options(60., "ms", start=.05, end=.6))
        jaw, yaw = (take.signals[param(k)] for k in ("JawOpen", "HeadYaw"))
        self.assertAlmostEqual(take.settings.duration, .55)
        self.assertAlmostEqual(jaw.at(.02), .07 / .18)
        self.assertAlmostEqual(yaw.at(0.), .3)
        self.assertAlmostEqual(yaw.at(.55), .5)
        self.assertAlmostEqual(jaw.at(.55), 1 - .8 * .42 / .55)
        self.assertEqual(table.clock(30, "seconds")[-1], 730.)

    def test_frame_timecode_and_no_timestamp(self):
        for data in ("frame,foo\n72,10\n73,20", "\ufefffoo\n10\n20\n", "fps\ta\n60\t10\n60\t20",
                     "Timecode,BlendShapeCount,foo\n00:59:59:59.00,1,10\n01:00:00:00,1,20"):
            table = Table.parse("demo", data)
            self.assertAlmostEqual(table.clock(60)[1], 1 / 60)
        self.assertAlmostEqual(table.clock(59.94)[1], 1 / 59.94)
        with self.assertRaises(ValueError):
            table.clock(30)

    def test_face_and_head_mappings_are_editable_and_exact_names_win(self):
        labels = "headYaw,eyeBlinkLeft,jawOpen,mouthSmileLeft,mouthSmileRight,browInnerUp,ParamBrowRY"
        take = prepare(Table.parse("t", labels + "\n.2,0,25,0,0,0,0\n.45,100,50,40,20,70,-.1"),
                       Options(30, "row", angles="radians", percent=True, neutral=True))
        rig = Rig(LIVE2D, "", {param(k): (-30, 30) for k in (
            "ParamAngleX", "ParamEyeLOpen", "ParamMouthOpenY", "ParamMouthForm", "ParamBrowLY", "ParamBrowRY")})
        links = take.suggested(rig)
        self.assertEqual(len(links), 6)

        def pose(t):
            return {v.target.name: v.map(take.signals[k].at(t), None) for k, v in links.items()}

        self.assertEqual(pose(0.)["ParamAngleX"], 0.)
        end = pose(1 / 30)
        self.assertAlmostEqual(end["ParamAngleX"], math.degrees(.25))
        self.assertEqual(end["ParamEyeLOpen"], 0.)
        self.assertEqual(end["ParamMouthOpenY"], .5)
        self.assertEqual(end["ParamMouthForm"], .3)
        self.assertAlmostEqual(end["ParamBrowLY"], .7)
        self.assertEqual(end["ParamBrowRY"], -.1)
        link = Link(param("Eye")).invert((0., 1.))
        self.assertAlmostEqual(link.map(.9, (0., 1.)), .1)
        self.assertEqual(link.invert((0., 1.)), Link(param("Eye")))

    def test_bad_data_never_falls_back_to_arbitrary_timestamps(self):
        for text in ("", "time,a\n0,1", "time,foo,foo\n1,2,3\n2,3,4", "t,x\n4,1\n6,1E309",
                     "x,y\n1,NaN\n3,5", "time,Y\n.2,1\n.2,2", "time,Y\n1,0\n.8,4", "A,B\n1,2\n5",
                     "t,Parameter:t\n2,1\n3,2", "time,x\n3,\n4,", "Timecode,x\n00:70:10:99,2\n00:71:10:00,1"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                table = Table.parse("bad", text)
                prepare(table, Options(30, table.unit))

    def test_keep_off_grid_peaks_and_strict_order(self):
        table = Table.parse("t", "time,Param\n0,0\n.35,1\n.5000001,.25\n1,0")
        take = prepare(table, Options(2, table.unit))
        key = param("Param")
        rig = Rig(LIVE2D, "", {key: (0., 1.)})
        source = take.signals[key].times
        links = {key: Link(key)}
        clip = retarget.transfer(take, take.signals, rig, links, 2, samples=source)
        tracks = retarget.source(clip)
        self.assertAlmostEqual(tracks[key].at(.35), 1.)
        clock = output_times(tracks, 0., 1., 2, keep_keys=True)
        self.assertEqual(clock, (0., .35, .5000001, 1.))
        self.assertEqual(output_times(tracks, 0., 1., 2, keep_keys=False), (0., .5, 1.))
        for wrong in ((0., 0., 1.), (0., .5, .500001, 1.), (0., 1.1), (.2, 1.)):
            with self.assertRaises(ValueError):
                retarget.transfer(take, take.signals, rig, links, 2, samples=wrong)

    def test_smoothing_and_error_bounded_decimation(self):
        data = "time,Angle\n" + "".join(f"{i / 60},{i + (.05 if i % 2 else 0)}\n" for i in range(121))
        table = Table.parse("test", data)
        take = prepare(table, Options(60, "seconds"))
        src = param("Angle")
        other = prepare(table, Options(60, "seconds", smoothing=.04))
        self.assertLess(abs(other.signals[src].at(.75) - 45.), .049)
        rig = Rig(LIVE2D, "", {src: (0., 130.)})
        clip = retarget.transfer(take, take.signals, rig, {src: Link(src)}, 60, tolerance=.001)
        signal = retarget.source(clip)[src]
        self.assertEqual(len(signal.frames), 2)
        self.assertLess(max(abs(signal.at(t) - take.signals[src].at(t)) for t in retarget.times(2., 60)), .12)

    def test_export_import_and_source_protection(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            live = Live2DEditorSession(make_model(base))
            self.addCleanup(live.close)
            for family in ("3.8", "4.0", "4.1", "4.2", "4.3", "live2d"):
                if family != "live2d":
                    session = SpineEditorSession.open(numbered(base / family, family))
                    self.addCleanup(session.close)
                else:
                    session = live
                raw = "ParamAngleY" if family == "live2d" else "rotation:root"
                table = Table.parse("demo", f"time,{raw}\n10,-10\n10.25,13\n11,7")
                take = prepare(table, Options(24, "seconds"))
                rig = Rig.read(session)
                clip = retarget.transfer(take, take.signals, rig, take.suggested(rig), 24)
                attach(session, ((clip, "Demo"),))
                tracks = authored(session, "Demo")
                target = base / ("Demo.tsv" if family == "live2d" else "Demo.csv")
                write(session, target, tracks, retarget.times(.5, 24), origin=.125)
                output = Table.read(target)
                again = prepare(output, Options(24, output.unit))
                key = next(iter(take.signals))
                self.assertIn(key, again.suggested(rig))
                for t in retarget.times(.5, 24):
                    self.assertAlmostEqual(again.signals[key].at(t), take.signals[key].at(.125 + t))
                saved = target.read_bytes()
                with self.assertRaises(InterruptedError):
                    write(session, target, tracks, retarget.times(.5, 24), cancelled=lambda: True)
                with self.assertRaises(SourceFileError):
                    write(session, target, tracks, retarget.times(.5, 24), source=target)
                self.assertEqual(saved, target.read_bytes())
