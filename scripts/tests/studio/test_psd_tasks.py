"""The whole way of a PSD through the worker process, on an official sample."""
import tempfile
import unittest
from pathlib import Path

import flet_anim as anim

from app.studio import psd_tasks
from app.studio.live2d_editor_session import Live2DEditorSession

HIYORI = Path(__file__).resolve().parents[3] / ".models/live2d/Hiyori/Hiyori.model3.json"


@unittest.skipUnless(HIYORI.is_file() and anim.available("live2d"), "needs the sample model and the Live2D runtime")
class PsdTasksTests(unittest.TestCase):
    def setUp(self):
        self.session = Live2DEditorSession(HIYORI)
        self.addCleanup(self.session.close)
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)

    def test_export_edit_write_back_and_compare(self):
        from psd_tools import PSDImage

        session = self.session
        project = psd_tasks.create_project(session.capture_export_snapshot(), session.root / "psd")
        project = session.bind_psd_project(project)
        chosen = [d["id"] for d in session.mesh_data["drawables"] if d["texture_index"] == 0][:3]
        mesh = session.exact_pose_mesh(session.pose_at(None, 0), {}, {})
        seen = []
        out = psd_tasks.export_psd(project, name="Hat", mode=psd_tasks.COMPONENTS, parameters={}, selection=chosen,
                                   snapshot=session.capture_export_snapshot(), skin_source={"id": "original"},
                                   mesh_data=mesh, progress=seen.append)
        self.assertTrue(seen and max(seen) <= 1)
        self.assertEqual([(f.name, f.path) for f in psd_tasks.psd_files(out.project)], [("Hat", out.path)])
        document = PSDImage.open(out.path)
        layers = [layer for layer in document.descendants() if layer.kind == "pixel" and layer.width]
        self.assertTrue(layers)
        layers[0].opacity = 120
        document.save(out.path)

        done = psd_tasks.write_back([out.path], project=out.project, name="Pale hat", allow_shared=True)
        project = session.bind_psd_project(done.project)
        version = psd_tasks.versions(project)[0]
        self.assertEqual((version.token, version.name, version.comparable), (done.token, "Pale hat", True))
        self.assertEqual(psd_tasks.version_skin(project, done.token), {"id": "original"})
        self.assertNotEqual(done.textures[0].read_bytes(), session.texture_paths[0].read_bytes())
        record = session.import_psd_skin(psd_tasks.version_model(project, done.token), "Pale hat",
                                         project_file=project.project_file.relative_to(session.root).as_posix(), version=done.token)
        self.assertEqual(session.active_skin_id, record["id"])

        report = psd_tasks.compare_version(project, done.token, Path(self.temporary.name) / "compare",
                                           mesh_data=mesh)
        self.assertGreater(sum(v["changed_pixels"] for v in report["views"]), 0)
        self.assertEqual(report["views"][-1]["label"], "pose")

    def test_cancel_leaves_nothing(self):
        folder = self.session.root / "psd"
        with self.assertRaises(InterruptedError):
            psd_tasks.create_project(self.session.capture_export_snapshot(), folder, cancelled=lambda: True)
        self.assertFalse(folder.exists())
        self.assertEqual(list(self.session.root.glob(".psd-*")), [])


if __name__ == "__main__":
    unittest.main()
