"""Exercise the IMU demo under controlled clocks, no sensors or installed app required."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

src = Path(__file__).resolve().parents[2] / "main/assets/demo/imu/main.py"


class Demo(unittest.TestCase):
    def setUp(self):
        self.clock=0.
        self.calls=0
        self.ui=[]
        self.rate=types.SimpleNamespace(value="50")
        self.switch=types.SimpleNamespace(value=True)
        self.after_step=lambda:None
        self.imu=Mock()
        self.imu.enable.return_value=""
        self.imu.sample.return_value=None
        self.api=types.SimpleNamespace(imu=lambda:self.imu, imu_available=lambda:"accel gyro game",
                                      combo_box=lambda *a, **kw:self.rate, toggle=lambda *a, **kw:self.switch,
                                      label=self.label, button=lambda *a, **kw:types.SimpleNamespace(clicked=False),
                                      plot=Mock(), running=self.running, sleep=self.sleep)
        spec=importlib.util.spec_from_file_location('imu_demo', src)
        self.module=importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"ansylab":self.api}):
            spec.loader.exec_module(self.module)
        self.module.time=types.SimpleNamespace(time=lambda:self.clock,monotonic=lambda:self.clock)

    def running(self):
        self.calls+=1
        if self.calls>2000:
            raise AssertionError("demo waited too long")
        self.after_step()
        return self.clock<9

    def sleep(self,delta):
        self.clock+=delta

    def label(self, text, **kw):
        self.ui.append(text)
        return types.SimpleNamespace(set=self.ui.append)

    def test_missing_channel(self):
        self.imu.enable.return_value="不可用: game"
        self.module.main()
        self.assertIn("game",self.ui[-1])
        self.imu.sample.assert_not_called()
        self.imu.close.assert_called_once_with()

    def test_first_sample_timeout(self):
        self.module.main()
        self.assertTrue(3<=self.clock<=3.05)
        self.assertIn('3 秒',self.ui[-1])
        self.imu.close.assert_called_once_with()

    def test_rate_change_failure(self):
        self.after_step=lambda:setattr(self.rate,'value','200') if self.clock>=.1 else None
        self.imu.enable.side_effect=["","gyro 注册失败"]
        self.module.main()
        self.assertIn('gyro',self.ui[-1])
        self.assertLess(self.clock,.2)
        self.imu.close.assert_called_once_with()

    def test_pause_not_counted_against_timeout(self):
        self.after_step=lambda:setattr(self.switch,'value',self.clock>=4)
        self.module.main()
        self.assertTrue(7<=self.clock<=7.15)
        self.assertIn('3 秒',self.ui[-1])
        self.imu.close.assert_called_once_with()

    def test_rate_change_restarts_deadline(self):
        self.after_step=lambda:setattr(self.rate,'value','100') if self.clock>=2.5 else None
        self.module.main()
        self.assertTrue(5.5<=self.clock<=5.6)
        self.assertIn('3 秒',self.ui[-1])
        self.imu.close.assert_called_once_with()

    def test_stop_during_capture(self):
        i=0
        def sample():
            nonlocal i
            i+=1
            if i==3: raise KeyboardInterrupt()
            return ((1,2,3),(4,5,6),(7,8,9))
        self.imu.sample.side_effect=sample
        with self.assertRaises(KeyboardInterrupt):
            self.module.main()
        self.assertEqual(self.api.plot.return_value.push.call_count,6)
        self.imu.close.assert_called_once_with()


if __name__=='__main__':
    unittest.main(verbosity=2)
