"""Tests for the root bind helper. Run: python3 -m unittest deploy/i2c-bind/test_kingfisher_i2c_bind.py"""
import importlib.machinery
import importlib.util
import io
import os
import tempfile
import unittest

_here = os.path.dirname(os.path.abspath(__file__))
_loader = importlib.machinery.SourceFileLoader("kf_i2c_bind", os.path.join(_here, "kingfisher-i2c-bind"))
_spec = importlib.util.spec_from_loader("kf_i2c_bind", _loader)
helper = importlib.util.module_from_spec(_spec)
_loader.exec_module(helper)

WL = {"1-0047": "bmp280", "1-0068": "inv-icm45600-i2c"}


class Validate(unittest.TestCase):
    def test_valid_ids(self):
        for ok in ("1-0047", "1-0068", "0-0050", "13-00ab"):
            self.assertTrue(helper.valid_device(ok), ok)

    def test_invalid_ids(self):
        for bad in ("", "1-47", "1-0147", "1-00AB", "1-0047 ", "1-0047\n", "../1-0047",
                    "1-0047/../x", "a-0047", "1-00g0", "1-0047;id", "-0047"):
            self.assertFalse(helper.valid_device(bad), repr(bad))


class Whitelist(unittest.TestCase):
    def test_parse(self):
        text = "# c\n1-0047 bmp280 # x\n\n1-0068\tinv-icm45600-i2c\nbad line here\n../x drv\n1-0050 ../evil\n1-0051\n"
        self.assertEqual(helper.parse_whitelist(text), WL)

    def test_load_rejects_writable_or_non_root(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "wl")
            with open(p, "w") as f:
                f.write("1-0047 bmp280\n")
            os.chmod(p, 0o644)
            # Owned by the test user, not root: never trusted.
            if os.geteuid() != 0:
                self.assertEqual(helper.load_whitelist(p), {})
            os.chmod(p, 0o666)
            self.assertEqual(helper.load_whitelist(p), {})
        self.assertEqual(helper.load_whitelist("/nonexistent/wl"), {})


class Bind(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sys = self.tmp.name
        os.makedirs(os.path.join(self.sys, "bus/i2c/devices/1-0047"))
        os.makedirs(os.path.join(self.sys, "bus/i2c/drivers/bmp280"))
        self.bindfile = os.path.join(self.sys, "bus/i2c/drivers/bmp280/bind")
        open(self.bindfile, "w").close()

    def tearDown(self):
        self.tmp.cleanup()

    def run_bind(self, dev, wl=WL):
        err = io.StringIO()
        return helper.bind(dev, wl, sysfs=self.sys, err=err), err.getvalue()

    def bound_value(self):
        return open(self.bindfile).read()

    def test_binds_whitelisted(self):
        rc, _ = self.run_bind("1-0047")
        self.assertEqual(rc, 0)
        self.assertEqual(self.bound_value(), "1-0047")

    def test_rejects_bad_id_and_not_whitelisted(self):
        for dev in ("../1-0047", "1-47", "1-0047;x"):
            self.assertEqual(self.run_bind(dev)[0], 2)
        self.assertEqual(self.run_bind("1-0050")[0], 2)
        self.assertEqual(self.run_bind("1-0047", wl={})[0], 2)
        self.assertEqual(self.bound_value(), "")

    def test_missing_client(self):
        self.assertEqual(self.run_bind("1-0068")[0], 3)

    def test_already_bound_same_driver_is_ok_and_writes_nothing(self):
        os.symlink("../../../../bus/i2c/drivers/bmp280",
                   os.path.join(self.sys, "bus/i2c/devices/1-0047/driver"))
        self.assertEqual(self.run_bind("1-0047")[0], 0)
        self.assertEqual(self.bound_value(), "")

    def test_bound_to_other_driver_refused(self):
        os.symlink("../../../../bus/i2c/drivers/other",
                   os.path.join(self.sys, "bus/i2c/devices/1-0047/driver"))
        self.assertEqual(self.run_bind("1-0047")[0], 3)
        self.assertEqual(self.bound_value(), "")

    def test_driver_not_loaded(self):
        os.remove(self.bindfile)
        os.rmdir(os.path.dirname(self.bindfile))
        self.assertEqual(self.run_bind("1-0047")[0], 4)

    def test_kernel_refusal(self):
        os.remove(self.bindfile)
        os.mkdir(self.bindfile)  # open(..., "w") fails with EISDIR
        self.assertEqual(self.run_bind("1-0047")[0], 5)


if __name__ == "__main__":
    unittest.main()
