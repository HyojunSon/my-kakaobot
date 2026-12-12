"""Server-only persistence for daily series and complete scan snapshots."""
import base64
import json
import uuid
import zlib
import requests
from api.analysis_store import server_connection


def encode_state(state):
    result={k:v for k,v in state.items() if k!='bars'}
    raw=json.dumps(state['bars'],separators=(',',':'),allow_nan=False).encode()
    result['bars_z']=base64.b64encode(zlib.compress(raw)).decode('ascii')
    result['bar_count']=len(state['bars'])
    return result


def decode_state(state):
    if 'bars_z' not in state:return state
    result={k:v for k,v in state.items() if k not in {'bars_z','bar_count'}}
    inflater=zlib.decompressobj()
    raw=inflater.decompress(base64.b64decode(state['bars_z']),20_000_001)
    if len(raw)>20_000_000 or not inflater.eof:raise ValueError('Invalid cached history size')
    result['bars']=json.loads(raw)
    if len(result['bars'])!=state['bar_count']:raise ValueError('Invalid cached history count')
    return result


class MarketCacheStore:
    def __init__(self):
        self.url,self.headers=server_connection()
        self.http=requests.Session()
        self.owner=str(uuid.uuid4())

    def request(self,method,path,params=None,payload=None):
        try:
            response=self.http.request(method,self.url+'/rest/v1/'+path,params=params,json=payload,
                headers={**self.headers,'Prefer':'resolution=merge-duplicates,return=minimal'},
                timeout=(3,20),allow_redirects=False)
            if response.status_code not in {200,201,204,206}:
                raise RuntimeError(f'Market cache unavailable (HTTP {response.status_code}); check migration 005')
            return response.json() if response.content else None
        except (requests.RequestException,ValueError):
            raise RuntimeError('Market cache request failed') from None

    def claim(self):return self.request('POST','rpc/claim_market_scan',payload={'p_owner':self.owner}) is True
    def release(self):self.request('POST','rpc/release_market_scan',payload={'p_owner':self.owner})

    def read_states(self,codes):
        rows=self.request('GET','market_daily_cache',{'select':'symbol,state','symbol':'in.('+','.join(codes)+')'})
        return {r['symbol']:decode_state(r['state']) for r in rows}

    def save_states(self,states):
        if states:self.request('POST','market_daily_cache',{'on_conflict':'symbol'},[
            {'symbol':code,'state':encode_state(state),'fetched_at':state['fetched_at']}
            for code,state in states.items()])

    def save_scan(self,key,scan):
        self.request('POST','ma256_scan_runs',{'on_conflict':'run_key'},{'run_key':key,'scan':scan})

    def find_scan(self,key):
        rows=self.request('GET','ma256_scan_runs',{'select':'scan','run_key':'eq.'+key,'limit':'1'})
        return rows[0]['scan'] if rows else None

    def read_scan(self,key):
        scan=self.find_scan(key)
        if scan is None:raise RuntimeError('Full-market 256 scan not ready; run the market worker first')
        return scan
