"""Check deployed server without printing secrets. --send-test sends one message."""
import argparse
from pathlib import Path
from urllib.parse import urlsplit
import requests


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('url',nargs='?')
    parser.add_argument('--send-test',action='store_true')
    args=parser.parse_args()
    url=(args.url or input('카카오봇 Vercel 배포 주소를 붙여 넣으세요: ')).strip().rstrip('/')
    parsed=urlsplit(url)
    if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path:
        parser.error('https://프로젝트.vercel.app 형태의 주소만 입력하세요.')
    path=Path(__file__).resolve().parents[1]/'.env.telegram.local'
    values=dict(line.split('=',1) for line in path.read_text(encoding='utf-8').splitlines() if '=' in line)
    secret=values.get('CRON_SECRET','')
    if not secret:parser.error('CRON_SECRET is missing from .env.telegram.local')
    endpoint='/api/telegram/test' if args.send_test else '/api/telegram/status'
    try:
        response=requests.request('POST' if args.send_test else 'GET',url+endpoint,
                                  headers={'Authorization':'Bearer '+secret},timeout=(5,30),allow_redirects=False)
        print('HTTP',response.status_code)
        print(response.json())
    except (requests.RequestException,ValueError):
        print('연결 결과를 확인하지 못했습니다. Vercel 배포 주소와 로그를 확인하세요.')
        raise SystemExit(1) from None
    if not response.ok:raise SystemExit(1)


if __name__=='__main__':main()
