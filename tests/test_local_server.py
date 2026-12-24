"""The local servers (builder and built apps) take many connections at once: a refused one is a page without its style or script."""
import os
import socket
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import builder  # noqa: E402
from h2e import jobs  # noqa: E402
from h2e.launcher import render_launcher  # noqa: E402


class LocalServerTests(unittest.TestCase):
    def test_forty_connections_at_once(self):
        server = builder.LocalServer(('127.0.0.1', 0), builder.BuilderHTTPHandler)
        self.addCleanup(server.server_close)
        for _ in range(40):                                      # nothing is accepted yet: all of them have to wait in line
            conn = socket.create_connection(server.server_address, timeout=5)
            self.addCleanup(conn.close)

    def test_only_the_result_of_a_finished_build_can_be_started(self):
        run = builder.BuilderHTTPHandler._run_built
        with tempfile.TemporaryDirectory() as root, mock.patch.object(builder.os, 'startfile', create=True) as start:
            exe, text = os.path.join(root, 'a.exe'), os.path.join(root, 'a.txt')
            for path in (exe, text):
                open(path, 'w').close()

            def job(kind, path, status='done'):
                made = jobs.Job(kind)
                made.status, made.result = status, {'success': True, 'exePath': path}
                jobs.JOBS[made.id] = made
                self.addCleanup(jobs.JOBS.pop, made.id)
                return made.id
            for bad in ('', exe, job('build-universal', text), job('install-tool', exe), job('build-universal', exe, 'error'),
                        job('build-universal', exe + 'x.exe')):
                self.assertFalse(run(bad)['success'], bad)
            start.assert_not_called()
            self.assertTrue(run(job('build-universal', exe))['success'])
            start.assert_called_once_with(exe, cwd=root)

    def test_built_apps_use_the_same_queue(self):
        source = render_launcher({'title': 'X'})
        compile(source, 'launcher', 'exec')
        self.assertIn('request_queue_size = 128', source)
        self.assertIn('LocalServer(("127.0.0.1", port)', source)


if __name__ == '__main__':
    unittest.main()
