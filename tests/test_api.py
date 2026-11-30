import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from app import create_server
from salad.store import Store

class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.server=create_server(Store(Path(self.tmp.name)/'db'),port=0)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True); self.thread.start()
        self.port=self.server.server_address[1]
    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(); self.tmp.cleanup()
    def request(self,path='/api/state',method='GET',body=None,headers=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.port)
        conn.request(method,path,body=json.dumps(body) if body is not None else None,headers=headers or {})
        response=conn.getresponse(); code=response.status; data=response.read(); conn.close()
        return code,json.loads(data) if data.startswith(b'{') else data
    def auth(self):
        _,state=self.request()
        return {'Origin':f'http://127.0.0.1:{self.port}','X-CSRF-Token':state['token'],'Content-Type':'application/json'}
    def test_host_and_origin_and_token_are_required(self):
        self.assertEqual(self.request(headers={'Host':'evil.test'})[0],403)
        self.assertEqual(self.request('/api/settings','POST',{})[0],403)
        headers=self.auth();headers['Origin']='https://evil.test'
        self.assertEqual(self.request('/api/settings','POST',{},headers)[0],403)

    def test_serve_requires_the_configured_host_identity_and_https_origin(self):
        origin = "https://salad.example.ts.net"
        identity = "owner@example.test"
        with create_server(self.server.service.store, port=0, serve_origin=origin, serve_user=identity) as proxy:
            worker = threading.Thread(target=proxy.serve_forever)
            worker.start()
            self.port = proxy.server_port
            try:
                host = {"Host": "salad.example.ts.net"}
                headers = {**host, "Tailscale-User-Login": identity}
                self.assertEqual(self.request()[0], 403)
                self.assertEqual(self.request(headers=host)[0], 403)
                self.assertEqual(self.request(headers={**headers, "Tailscale-User-Login": "other"})[0], 403)
                status, state = self.request(headers=headers)
                self.assertEqual(status, 200)
                headers.update({"Content-Type": "application/json", "X-CSRF-Token": state["token"]})
                cfg = {"enabled": False, "hour": 10, "minute": 0, "weekdays": [0]}
                self.assertEqual(self.request("/api/settings", "POST", cfg,
                                              {**headers, "Origin": "http://salad.example.ts.net"})[0], 403)
                self.assertEqual(self.request("/api/settings", "POST", cfg,
                                              {**headers, "Origin": origin})[0], 200)
            finally:
                proxy.shutdown()
                worker.join()
    def test_setting_validation_and_reload(self):
        headers=self.auth()
        cfg={'enabled':False,'hour':12,'minute':30,'weekdays':[0,2]}
        self.assertEqual(self.request('/api/settings','POST',cfg,headers)[0],200)
        self.assertEqual(self.request()[1]['settings']['weekdays'],[0,2])
        self.assertEqual(self.request('/api/settings','POST',cfg|{'hour':24},headers)[0],400)
    def test_schedule_cannot_enable_before_connection_check(self):
        cfg={'enabled':True,'hour':10,'minute':0,'weekdays':[0]}
        self.assertEqual(self.request('/api/settings','POST',cfg,self.auth())[0],409)
    def test_active_job_rejected_without_touching_browser(self):
        self.server.service.store.start_run('check')
        self.assertEqual(self.request('/api/check','POST',{},self.auth())[0],409)
    def test_unknown_api_and_missing_assets_return_404(self):
        self.assertEqual(self.request('/api/missing')[0],404)
        self.assertEqual(self.request('/../README.md')[0],404)

    def test_auto_login_preference_round_trip_and_validation(self):
        headers=self.auth()
        code,_=self.request('/api/auth-preferences','POST',{'auto_login':False},headers)
        self.assertEqual(code,200)
        self.assertFalse(self.request()[1]['auth_preferences']['auto_login'])
        self.assertEqual(self.request('/api/auth-preferences','POST',{'auto_login':'false'},headers)[0],400)

    def test_cancel_and_selected_dates_validate_before_starting_browser(self):
        headers=self.auth()
        self.assertEqual(self.request('/api/cancel','POST',{'date':'2026-11-09','order_id':'receipt'},headers)[0],400)
        self.assertEqual(self.request('/api/run','POST',{'confirm':True,'dates':['2099-01-01']},headers)[0],400)
