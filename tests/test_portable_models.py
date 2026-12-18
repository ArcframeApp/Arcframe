"""Keep portable animation assets in sync with the models selected by the desktop."""
import hashlib
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest

import rife425_engine
import video_sr


ROOT = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(ROOT / "packaging/build_portable.py"))
VERIFY = runpy.run_path(str(ROOT / ".github/scripts/verify_portable.py"))


class PortableModels(unittest.TestCase):
    def test_packaged_hashes_match_the_engines(self):
        full = BUILD["ANIMATION_FILES"]
        base = BUILD["ESRGAN_FILES"]
        for name, digest in video_sr.WEIGHTS.items():
            path = "models/" + name
            if name.startswith("realesrgan-x4plus."):
                self.assertIn(digest, base[path])
            else:
                self.assertEqual(full[path], digest)
        for name, digest in video_sr.CUGAN_FILES.items():
            self.assertEqual(full["realcugan/" + name], digest)
        for prefix, files in (
            ("rife425/", rife425_engine.RUNTIME),
            ("rife425/rife-v4.25/", rife425_engine.WEIGHTS["rife425"]),
            ("rife425/rife-v4.25-lite/", rife425_engine.WEIGHTS["rife425_lite"]),
            ("rife425/rife-v4.26/", rife425_engine.WEIGHTS["rife426"]),
            ("rife-v4.6/", rife425_engine.WEIGHTS["rife46"]),
        ):
            for name, (_, digest) in files.items():
                self.assertEqual(full[prefix + name], digest)

    def test_optional_modules_and_notices_are_available_offline(self):
        for name in ("render_eta.py", "third_party/realcugan/README.md",
                     "third_party/realcugan/LICENSE.ncnn", "third_party/realcugan/LICENSE.realcugan"):
            self.assertIn(name, BUILD["APP_FILES"])
            self.assertTrue((ROOT / name).is_file())

    def test_basic_build_rejects_leftover_animation_weights(self):
        with TemporaryDirectory() as tmp:
            dest = Path(tmp)
            sources = {}
            BUILD["install_models"](dest, None, sources)
            self.assertNotIn("Animation models", sources)
            leftover = dest / "app/tools/rife-v4.6/flownet.bin"
            leftover.parent.mkdir(parents=True)
            leftover.write_bytes(b"leftover")
            with self.assertRaisesRegex(RuntimeError, "--model-dir"):
                BUILD["install_models"](dest, None, sources)

    def test_release_check_distinguishes_base_incomplete_and_changed_models(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            name = "rife-v4.6/flownet.param"
            model = root / "app/tools" / name
            model.parent.mkdir(parents=True)
            files = {name: hashlib.sha256(b"correct").hexdigest()}
            build = root / "packaging/build_portable.py"
            build.parent.mkdir()
            build.write_text(f"ANIMATION_FILES = {files!r}", encoding="utf-8")
            sources = root / "licenses/sources.json"
            sources.parent.mkdir()
            sources.write_text("{}", encoding="utf-8")
            verify = VERIFY["verify_animation_models"]
            verify(root, root)
            model.write_bytes(b"correct")
            with self.assertRaisesRegex(ValueError, "inventory"):
                verify(root, root)
            sources.write_text(json.dumps({"Animation models": {"files": files}}), encoding="utf-8")
            verify(root, root)
            model.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                verify(root, root)
