"""Copy only legacy Telegram constants to a git-ignored local env file.

Never import or execute the trading agent, and never print credential values.
"""
import ast
import os
import re
import secrets
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def prepare():
    destination=ROOT/'.env.telegram.local'
    if destination.exists():
        print('Existing .env.telegram.local kept; no credentials overwritten.')
        return
    source=ROOT.parent/'my_stock_agent/telegram.py'
    constants={}
    for node in ast.parse(source.read_text(encoding='utf-8-sig')).body:
        if isinstance(node,ast.Assign) and isinstance(node.value,ast.Constant):
            for target in node.targets:
                if isinstance(target,ast.Name) and target.id in {'telegram_token','chat_id'}:
                    constants[target.id]=str(node.value.value).strip()
    token=constants.get('telegram_token','');chat=constants.get('chat_id','')
    if not re.fullmatch(r'\d+:[A-Za-z0-9_-]+',token) or not re.fullmatch(r'-?\d+|@[A-Za-z0-9_]{5,}',chat):
        raise RuntimeError('Legacy Telegram configuration is incomplete; no env file written')
    text=f'TELEGRAM_BOT_TOKEN={token}\nTELEGRAM_CHAT_ID={chat}\nCRON_SECRET={secrets.token_urlsafe(32)}\n'
    descriptor=os.open(destination,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(descriptor,'w',encoding='utf-8') as stream:stream.write(text)
    print('Prepared .env.telegram.local from the existing bot; credential values were not printed.')


if __name__=='__main__':prepare()
