"""Review regression tests: real HTTP handler, isolated SQLite, mocked AI only."""
import copy
import http.client
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
import db
from prescription import prepare_intake, validate_prescription
from test_global_prescription import intake, valid

class ReviewTests(unittest.TestCase):
    def test_intake_tailoring_and_malformed(self):
        profile = intake()
        profile.update(age=60, gender='female', height=160, weight=65, bf=30,
                       activityLevel='sedentary', diet='vegetarian', budget='medium', time='evening')
        clean, q = prepare_intake(profile)
        for k in ('age','gender','height','weight','bf','activityLevel','diet','budget','time'):
            self.assertEqual(clean[k], profile[k])
        for field, value in [('duration', 'bad'), ('weight', float('nan'))]:
            with self.assertRaises(ValueError): prepare_intake(dict(profile, **{field:value}))
        bad = valid(); bad['workouts'][0]['exercises'][0]['equipment'] = []
        self.assertTrue(validate_prescription(bad, intake()))
        bad = valid(); bad['title'] = 'Guaranteed spinal realignment'
        self.assertTrue(validate_prescription(bad, intake()))

    def test_identity_bound_server_completion(self):
        state = {'program': {'schemaVersion':2,'workouts':[{'id':'a','exercises':[{'name':'Squat','equipmentId':'bodyweight'}]}]},
                 'trainingLocation':'home','checks':{'a_0':True}}
        self.assertEqual(db.count_completed_days(state),0)
        state['checks']['a_0::home::Squat|bodyweight||']=True
        self.assertEqual(db.count_completed_days(state),1)
        state['program']['workouts'][0]['exercises'][0]['name']='Bridge'
        self.assertEqual(db.count_completed_days(state),0)

    def test_http_success_invalid_clarification_no_state_write(self):
        with tempfile.TemporaryDirectory(prefix='fitness-api-', dir=os.environ.get('TMPDIR')) as tmp:
            db_path = str(Path(tmp)/'fitness.db')
            old_path = db.get_db_path()
            db.set_db_path(db_path); db.init_db(db_path)
            db.save_state('isolated', {'program':{'title':'Keep prior'},'loads':{'old_0':'45'}})
            before = db.get_state('isolated')
            def provider(req, data=None, timeout=None):
                return io.BytesIO(json.dumps({'choices':[{'message':{'content':json.dumps(valid())},'finish_reason':'stop'}]}).encode())
            class QuietHandler(server.DashboardHandler):
                def log_message(self, *args): pass
            httpd = server.ThreadingHTTPServer(('127.0.0.1',0),QuietHandler)
            thread = threading.Thread(target=httpd.serve_forever,daemon=True); thread.start()
            try:
                with patch.object(server,'get_session_user',return_value='isolated'), patch.object(server,'ai_provider_chain',return_value=[{'name':'mock','url':'http://mock.invalid','model':'mock','key_env':'MOCK'}]), patch.object(server,'env_key',return_value='test-only'), patch.object(server,'provider_urlopen',side_effect=provider) as calls:
                    for profile, expected in [(intake(),'success'),(dict(intake(), frequency=2),'invalid'),(dict(intake(), equipmentContext={}), 'clarification')]:
                        conn = http.client.HTTPConnection(*httpd.server_address,timeout=5)
                        conn.request('POST','/api/ai/prescribe',json.dumps({'intake':profile}),{'Content-Type':'application/json'})
                        response=conn.getresponse(); body=json.loads(response.read()); conn.close()
                        if expected=='success': self.assertEqual(response.status,200); self.assertTrue(body['ok']); self.assertEqual(body['prescription']['schemaVersion'],2)
                        elif expected=='invalid': self.assertEqual(response.status,400); self.assertFalse(body['ok'])
                        else: self.assertEqual(response.status,200); self.assertEqual(body['status'],'needs_clarification')
                    self.assertEqual(calls.call_count,1)
                self.assertEqual(db.get_state('isolated'),before)
            finally:
                httpd.shutdown(); httpd.server_close(); thread.join(); db.set_db_path(old_path)

if __name__=='__main__': unittest.main(verbosity=2)
