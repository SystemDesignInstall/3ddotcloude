"""Regression coverage for independent native engine environment and cancellation."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

from native_process import launch, stop


class NativeProcessTests(unittest.TestCase):
    def test_external_python_environment_only(self):
        with patch.dict(os.environ, {'PYTHONHOME':'bad-home','PYTHONPATH':'bad-path',
                                    'SPATIAL_ENGINE_TEST':'keep'}, clear=False):
            with patch('native_process.sys.frozen', False, create=True), patch('native_process.subprocess.Popen') as popen:
                launch(['engine'], Path('.'), clean_python=True)
                env = popen.call_args.kwargs['env']
                self.assertNotIn('PYTHONHOME', env)
                self.assertNotIn('PYTHONPATH', env)
                self.assertEqual(env['SPATIAL_ENGINE_TEST'], 'keep')
                self.assertEqual(os.environ['PYTHONHOME'], 'bad-home')
                launch(['engine'], Path('.'))
                self.assertEqual(popen.call_args.kwargs['env']['PYTHONHOME'], 'bad-home')

    @unittest.skipIf(os.name == 'nt', 'POSIX loader environment')
    def test_frozen_linux_loader_environment(self):
        with patch('native_process.sys.frozen', True, create=True), patch('native_process.subprocess.Popen') as popen:
            with patch.dict(os.environ, {'LD_LIBRARY_PATH':'private','LD_LIBRARY_PATH_ORIG':'original'}, clear=False):
                launch(['engine'], Path('.'))
                self.assertEqual(popen.call_args.kwargs['env']['LD_LIBRARY_PATH'], 'original')
                self.assertTrue(popen.call_args.kwargs['start_new_session'])
                self.assertEqual(os.environ['LD_LIBRARY_PATH'], 'private')

    @unittest.skipUnless(os.name == 'nt', 'Windows DLL isolation')
    def test_windows_restore_even_on_spawn_failure(self):
        with patch('native_process.sys.frozen', True, create=True), patch('native_process.sys._MEIPASS', 'private', create=True), patch('ctypes.windll.kernel32.SetDllDirectoryW', return_value=1) as dll, patch('native_process.subprocess.Popen', side_effect=OSError('spawn failed')):
            with self.assertRaises(OSError):
                launch(['engine.exe'], Path('.'))
            self.assertEqual([x.args for x in dll.call_args_list], [(None,),('private',)])

    def test_real_native_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            child = launch([sys.executable,'-c','import time; time.sleep(30)'], Path(tmp))
            try:
                self.assertIsNone(child.poll())
            finally:
                stop(child)
            self.assertIsNotNone(child.poll())

    def test_already_exited_process_not_terminated(self):
        process = Mock()
        process.poll.return_value = 0
        stop(process)
        process.terminate.assert_not_called()


if __name__ == '__main__':
    unittest.main()
