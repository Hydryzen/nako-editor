import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECK = "import sys, platform_support; print(any(m.startswith('mobile') for m in sys.modules))"


class PlatformSeparationTests(unittest.TestCase):
    def loads_mobile(self, **extra):
        env = {k: v for k, v in os.environ.items()
               if k not in ("NAKO_MOBILE", "ANDROID_ARGUMENT")}
        out = subprocess.run([sys.executable, "-c", CHECK], cwd=ROOT, env={**env, **extra},
                             capture_output=True, text=True, check=True)
        return out.stdout.strip() == "True"

    def test_desktop_never_imports_mobile_code(self):
        self.assertFalse(self.loads_mobile())

    def test_mobile_replaces_the_platform_functions(self):
        self.assertTrue(self.loads_mobile(NAKO_MOBILE="1"))
