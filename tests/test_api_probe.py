import contextlib
import io
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import api_probe  # noqa: E402


def run(side_effect, hosts=('a.example',)):
    out = io.StringIO()
    with mock.patch.object(api_probe.urllib.request, 'urlopen', side_effect=side_effect) as urlopen, \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        ok = api_probe.main(list(hosts), attempts=3, timeout=1, pause=0)
    return ok, out.getvalue().strip(), urlopen.call_count


class ProbeTests(unittest.TestCase):
    def test_answer_is_reachable(self):
        self.assertEqual(run([mock.MagicMock()]), (True, 'reachable=true', 1))

    def test_http_error_is_reachable(self):
        error = urllib.error.HTTPError('https://a.example/', 404, 'Not Found', {}, None)
        self.assertEqual(run([error]), (True, 'reachable=true', 1))

    def test_recovers_after_timeout(self):
        self.assertEqual(run([TimeoutError(), mock.MagicMock()]), (True, 'reachable=true', 2))

    def test_connection_failures_are_unreachable(self):
        failures = [urllib.error.URLError('timed out'), TimeoutError(), ConnectionResetError()]
        self.assertEqual(run(failures), (False, 'reachable=false', 3))

    def test_one_unreachable_host_is_enough(self):
        side = [mock.MagicMock()] + [urllib.error.URLError('timed out')] * 3
        self.assertEqual(run(side, hosts=('a.example', 'b.example')), (False, 'reachable=false', 4))


if __name__ == '__main__':
    unittest.main()
