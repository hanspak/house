"""Check whether this machine can reach the public data API servers.

GitHub Actions runners sometimes cannot connect to Korean government servers at all
(every request times out), while another runner at the same moment works fine.
The workflow runs this after a failed collection: if a server is unreachable, it
starts the collection again on a fresh runner.

Any HTTP answer (even 4xx/5xx) counts as reachable; only connection errors count
as unreachable. Prints `reachable=true|false` for $GITHUB_OUTPUT and always exits 0.
"""
import argparse
import sys
import time
import urllib.error
import urllib.request

HOSTS = ('apis.data.go.kr',)


def reachable(host, attempts=3, timeout=15, pause=10):
    for attempt in range(attempts):
        if attempt:
            time.sleep(pause)
        try:
            urllib.request.urlopen(urllib.request.Request(f'https://{host}/', method='HEAD'), timeout=timeout).close()
            return True
        except urllib.error.HTTPError:
            return True
        except (urllib.error.URLError, OSError) as e:
            print(f'{host} 연결 실패 ({attempt + 1}/{attempts}): {type(e).__name__}', file=sys.stderr, flush=True)
    return False


def main(hosts, attempts=3, timeout=15, pause=10):
    down = [h for h in hosts if not reachable(h, attempts, timeout, pause)]
    if down:
        print(f'연결되지 않는 서버: {", ".join(down)}', file=sys.stderr, flush=True)
    print(f'reachable={"false" if down else "true"}', flush=True)
    return not down


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('hosts', nargs='*', default=list(HOSTS))
    parser.add_argument('--attempts', type=int, default=3)
    parser.add_argument('--timeout', type=int, default=15)
    args = parser.parse_args()
    main(args.hosts, args.attempts, args.timeout)
