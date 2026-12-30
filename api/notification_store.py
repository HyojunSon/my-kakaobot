"""Durable, compare-and-swap claims and per-message Telegram progress."""
import uuid
from datetime import datetime,timedelta,timezone
import requests
from api.analysis_store import server_connection

LEASE_SECONDS=180


class DeliveryStateError(RuntimeError):
    pass


class NotificationStore:
    def __init__(self):
        self.url,self.headers=server_connection()
        self.http=requests.Session()
        self.row=None

    def _request(self,method,params,payload=None):
        headers={**self.headers,'Prefer':'return=representation'}
        if method=='POST':headers['Prefer']='resolution=ignore-duplicates,return=representation'
        try:
            response=self.http.request(method,self.url+'/rest/v1/telegram_deliveries',
                params=params,headers=headers,json=payload,timeout=(2,5),allow_redirects=False)
            if response.status_code not in {200,201,204}:
                raise DeliveryStateError(f'Supabase telegram_deliveries unavailable (HTTP {response.status_code})')
            rows=response.json()
            if not isinstance(rows,list):raise DeliveryStateError('Invalid notification state response')
            return rows
        except (requests.RequestException,ValueError):
            raise DeliveryStateError('Notification state request failed') from None

    @staticmethod
    def _lease():
        return (datetime.now(timezone.utc)+timedelta(seconds=LEASE_SECONDS)).isoformat()

    def claim(self,key):
        owner=str(uuid.uuid4());now=datetime.now(timezone.utc)
        rows=self._request('POST',{'on_conflict':'run_key'},dict(run_key=key,status='running',
                 owner_id=owner,lease_expires_at=self._lease(),next_part=0))
        if rows:self.row=rows[0];return True
        rows=self._request('GET',{'run_key':'eq.'+key,'select':'*'})
        if not rows:raise DeliveryStateError('Notification state disappeared')
        old=rows[0];self.row=old
        if old['status'] in {'sent','empty','uncertain'}:return False
        lease=datetime.fromisoformat(old['lease_expires_at'].replace('Z','+00:00'))
        if old['status']=='running' and lease>now:return False
        filters={'run_key':'eq.'+key,'owner_id':'eq.'+old['owner_id'],'status':'eq.'+old['status']}
        if old['status']=='running':filters['lease_expires_at']='lte.'+now.isoformat()
        if old.get('inflight_part') is not None:
            rows=self._request('PATCH',filters,{'status':'uncertain','updated_at':now.isoformat()})
            if rows:self.row=rows[0]
            return False
        rows=self._request('PATCH',filters,dict(owner_id=owner,status='running',lease_expires_at=self._lease(),updated_at=now.isoformat()))
        if rows:self.row=rows[0];return True
        return False

    def _update(self,**values):
        now=datetime.now(timezone.utc)
        filters={'run_key':'eq.'+self.row['run_key'],'owner_id':'eq.'+self.row['owner_id'],
                 'status':'eq.running','lease_expires_at':'gt.'+now.isoformat()}
        values.update(updated_at=now.isoformat(),lease_expires_at=self._lease())
        rows=self._request('PATCH',filters,values)
        if not rows:raise DeliveryStateError('Notification lease was lost')
        self.row=rows[0]

    def prepare(self,messages):self._update(messages=messages)
    def start_part(self):self._update(inflight_part=self.row['next_part'])
    def acknowledge(self,message_id):
        ids=self.row.get('message_ids') or []
        self._update(next_part=self.row['next_part']+1,inflight_part=None,message_ids=ids+[message_id])
    def finish(self):self._update(status='sent' if self.row['messages'] else 'empty')
    def fail(self,uncertain=False):
        values={'status':'uncertain' if uncertain else 'failed'}
        if not uncertain:values['inflight_part']=None
        self._update(**values)
