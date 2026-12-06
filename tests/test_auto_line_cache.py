import asyncio
import json
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from fastapi import BackgroundTasks
from api import auto_line_cache as cache
from api.index import chat_handler, send_chart_request


class AutomaticLineCacheTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.patch=patch.object(cache,'DIRECTORY',Path(self.directory.name));self.patch.start()
        cache._memory.clear()
        x=np.arange(150,dtype=float)+100
        self.df=pd.DataFrame(dict(Open=x,High=x+2,Low=x-2,Close=x,Volume=x*10),
                             index=pd.bdate_range('2020-01-01',periods=len(x)))

    def tearDown(self):
        self.patch.stop();cache._memory.clear();self.directory.cleanup()

    def test_message_and_image_share_geometry_and_disk_survives_memory_clear(self):
        compute=Mock(return_value=[{'price':100}])
        first=cache.cached_drawings('TEST',self.df,compute);first[0]['price']=0
        cache._memory.clear()
        second=cache.cached_drawings('TEST',self.df,compute)
        self.assertEqual(second,[{'price':100}]);compute.assert_called_once()

    def test_revised_history_and_engine_version_invalidate(self):
        compute=Mock(return_value=[])
        cache.cached_drawings('TEST',self.df,compute)
        revised=self.df.copy();revised.iloc[5,revised.columns.get_loc('Close')]+=1
        cache.cached_drawings('TEST',revised,compute)
        with patch.object(cache,'engine_version',return_value='new-version'):
            cache.cached_drawings('TEST',revised,compute)
        self.assertEqual(compute.call_count,3)

    def test_intraday_prices_do_not_recalculate_completed_daily_geometry(self):
        now=datetime.combine(self.df.index[-1].date(),datetime.min.time(),ZoneInfo('Asia/Seoul')).replace(hour=12)
        compute=Mock(return_value=[])
        complete=cache.completed_frame
        with patch.object(cache,'completed_frame',side_effect=lambda df:complete(df,now)):
            cache.cached_drawings('TEST',self.df,compute)
            revised=self.df.copy();revised.iloc[-1,revised.columns.get_loc('Close')]+=20
            cache.cached_drawings('TEST',revised,compute)
        compute.assert_called_once()
        self.assertEqual(len(compute.call_args.args[0]),len(self.df)-1)
        self.assertNotEqual(revised.Close.iloc[-1],self.df.Close.iloc[-1])
        self.assertEqual(len(complete(self.df,now.replace(hour=16))),len(self.df))

    def test_concurrent_requests_calculate_once(self):
        count=0;lock=threading.Lock()
        def compute(df):
            nonlocal count
            with lock:count+=1
            time.sleep(.03)
            return []
        with ThreadPoolExecutor(max_workers=6) as pool:
            results=list(pool.map(lambda _:cache.cached_drawings('TEST',self.df,compute),range(6)))
        self.assertEqual(count,1);self.assertEqual(results,[[]]*6)

    def test_disk_failure_does_not_fail_chart(self):
        path=Path(self.directory.name)/'not-a-directory';path.write_text('fixture')
        with patch.object(cache,'DIRECTORY',path):
            self.assertEqual(cache.cached_drawings('TEST',self.df,lambda df:[]),[])

    def test_live_candles_are_refetched_while_geometry_is_reused(self):
        from api.chart_service import chart_data
        complete=cache.completed_frame
        now=datetime.combine(self.df.index[-1].date(),datetime.min.time(),ZoneInfo('Asia/Seoul')).replace(hour=12)
        revised=self.df.copy();revised.iloc[-1,revised.columns.get_loc('Close')]+=20
        with patch('api.chart_service.fetch_candles',side_effect=[self.df,revised]) as fetch, \
             patch('api.auto_trendlines.automatic_drawings',return_value=[]) as calculate, \
             patch.object(cache,'completed_frame',side_effect=lambda df:complete(df,now)):
            first,_=chart_data({'code':'TEST'},{'drawings':{}})
            second,_=chart_data({'code':'TEST'},{'drawings':{}})
        self.assertEqual(fetch.call_count,2);calculate.assert_called_once()
        self.assertNotEqual(first.Close.iloc[-1],second.Close.iloc[-1])


class FastChartCallbackTests(unittest.TestCase):
    def request(self,url='https://bot.kakao.com/callback/test'):
        async def body():return {'userRequest':{'utterance':'/차트 TEST','callbackUrl':url}}
        return SimpleNamespace(json=body,base_url='https://example.com/')

    def test_acknowledgement_does_not_wait_for_database_or_analysis(self):
        tasks=BackgroundTasks()
        with patch('api.index.load_snapshot') as load,patch('api.index.chart_response') as analyze:
            response=asyncio.run(chat_handler(self.request(),tasks))
        self.assertEqual(response,{'version':'2.0','useCallback':True})
        load.assert_not_called();analyze.assert_not_called()
        self.assertEqual(len(tasks.tasks),1)

    def test_invalid_callback_never_schedules_work(self):
        tasks=BackgroundTasks()
        response=asyncio.run(chat_handler(self.request('https://example.com/callback'),tasks))
        self.assertNotIn('useCallback',response);self.assertEqual(tasks.tasks,[])

    def test_background_failure_still_delivers_an_error(self):
        with patch('api.index.load_snapshot',side_effect=ValueError('unavailable')),patch('api.index.post_callback') as post:
            send_chart_request('https://bot.kakao.com/callback/test','TEST','https://example.com')
        post.assert_called_once()
        self.assertIn('template',post.call_args.args[1])

    def test_noncallback_timeout_returns_retry_and_finishes_calculation(self):
        async def scenario():
            tasks=BackgroundTasks()
            def calculate(*args):
                time.sleep(.03)
                return {'version':'2.0','template':{'outputs':[]}}
            with patch('api.index.SYNCHRONOUS_CHART_BUDGET',.001), \
                 patch('api.index.prepare_chart_reply',side_effect=calculate) as compute:
                response=await chat_handler(self.request(''),tasks)
                self.assertEqual(response['template']['quickReplies'][0]['messageText'],'/차트 TEST')
                self.assertEqual(len(tasks.tasks),1)
                await tasks()
                compute.assert_called_once()
        asyncio.run(scenario())

    def test_http_acknowledgement_is_sent_before_background_work(self):
        from api.index import app
        body=json.dumps({'userRequest':{'utterance':'/차트 TEST',
             'callbackUrl':'https://bot.kakao.com/callback/test'}}).encode()
        state={'sent':False,'chunks':[]}
        async def receive():
            if not state.get('received'):
                state['received']=True
                return {'type':'http.request','body':body,'more_body':False}
            await asyncio.Event().wait()
        async def send(message):
            if message['type']=='http.response.body':
                state['chunks'].append(message.get('body',b''))
                if not message.get('more_body',False):state['sent']=True
        def background(*args):
            self.assertTrue(state['sent'])
            state['background']=True
        scope={'type':'http','asgi':{'version':'3.0','spec_version':'2.4'},
               'http_version':'1.1','method':'POST','path':'/api/chat',
               'raw_path':b'/api/chat','query_string':b'','scheme':'https',
               'headers':[(b'host',b'example.com'),(b'content-type',b'application/json')],
               'server':('example.com',443),'client':('127.0.0.1',1000),'root_path':''}
        with patch('api.index.send_chart_request',side_effect=background):
            asyncio.run(app(scope,receive,send))
        self.assertTrue(state['background'])
        self.assertTrue(json.loads(b''.join(state['chunks']))['useCallback'])


if __name__=='__main__':unittest.main()
