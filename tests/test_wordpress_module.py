"""Exercise the relocated WordPress module without credentials, services or an installed source skill."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "modules/wordpress"

# The standalone API suite imports adjacent helpers by name. Isolate its
# module path from other skills, and fail if a transport stops being fake.
CHECK = """
from pathlib import Path
import sys, unittest
def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "subprocess.Popen"}:
        raise AssertionError("Unexpected I/O in WordPress test")
sys.addaudithook(offline)
scripts = Path(sys.argv[1]) / "scripts"
sys.path.insert(0, str(scripts))
import content_api, siteseo_abilities
plan = content_api._parser().parse_args(["--profile","unused","apply","--manifest","unused"])
assert not (plan.execute or plan.allow_publish or plan.allow_update_published)
assert content_api.SUPPORTED == {
    "post","post_category","post_tag","media","product","product_category",
    "product_tag","product_attribute","attribute_term","variation",
}
seo = siteseo_abilities.build_parser().parse_args(
    ["--profile","unused","--post-id","1","apply","--data","unused"]
)
assert not seo.execute and not seo.allow_update_published
suite = unittest.defaultTestLoader.discover(str(scripts))
assert suite.countTestCases() >= 64, "Missing WordPress regression tests"
r = unittest.TextTestRunner().run(suite)
sys.exit(not r.wasSuccessful() or bool(r.skipped))
"""


class WordPressModuleTests(unittest.TestCase):
    def test_relocated_api_contracts(self):
        with tempfile.TemporaryDirectory() as directory:
            standalone = Path(directory) / "portable copy"
            shutil.copytree(MODULE, standalone)
            self.assertTrue((standalone / "guide.md").is_file())
            self.assertFalse(list(standalone.rglob("SKILL.md")))
            result = subprocess.run(
                [sys.executable, "-IB", "-c", CHECK, str(standalone)],
                cwd=directory, env={"HOME": directory, "PATH": os.defpath, "TMPDIR": directory},
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
