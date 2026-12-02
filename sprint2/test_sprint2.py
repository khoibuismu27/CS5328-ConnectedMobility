"""Sprint 2 regressions: real OS TCP sockets, reference twin/HTTP, no hardware."""
import json
import socket
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from urllib.request import urlopen
from urllib.error import HTTPError
from dataclasses import replace
from registry import Registry, Entity
from schema import MSG_STATE, MSG_HEARTBEAT
from reliable import Publisher, Observability, ReliableClient, Receiver, Relay, endpoint, Request, encode
from intersection import TwinStore, decide_b
from api import ReadAPI
from demo import run
from wire import send_frame


def body(x=4.):
    return {'x':x,'y':0.,'yaw':0.,'speed':.8}


class Harness(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.reg, self.obs = Registry(), Observability()
        self.pub = Publisher('car-1')
        self.reg.upsert(Entity('car-1','127.0.0.1',10001),seen=False)
        self.store = TwinStore(.12)
        self.client = ReliableClient(self.reg,self.obs,attempts=2,timeout=.15,backoff=.01)

    def add_node(self, name='car-2', apply=None, **kw):
        receiver = Receiver(name,self.reg,self.obs,apply or self.store.apply,**kw)
        node = self.stack.enter_context(endpoint(name,self.reg,receiver))
        self.reg.upsert(Entity(name,'127.0.0.1',node.actual_port),seen=False)
        return receiver,node

    def send(self,req,target='car-2'):
        return self.client.send(target,req)

    def test_ack_loss_is_idempotent(self):
        self.add_node(drop_ack=lambda req,status:status=='accepted')
        result=self.send(self.pub.request(MSG_STATE,body()))
        self.assertEqual((result.status,result.attempts),('duplicate',2))
        self.assertEqual(len(self.store.events),1)
        self.assertEqual(self.obs.snapshot()['retry'],1)

    def test_old_sequence_and_changed_duplicate_rejected(self):
        self.add_node()
        first=self.pub.request(MSG_STATE,body(2))
        second=self.pub.request(MSG_STATE,body(4))
        self.assertTrue(self.send(second).ok)
        self.assertEqual(self.send(first).status,'superseded')
        altered=replace(second,message=replace(second.message,body=body(9)))
        self.assertEqual(self.send(altered).status,'rejected')
        self.assertEqual(self.store.snapshot()['entities']['car-1']['pose']['x'],4)

    def test_restart_and_retired_session(self):
        self.add_node()
        first=self.pub.request(MSG_STATE,body())
        self.assertTrue(self.send(first).ok)
        new=Publisher('car-1')
        self.assertTrue(self.send(new.request(MSG_HEARTBEAT)).ok)
        self.assertIsNone(self.store.snapshot()['entities']['car-1']['pose'])
        self.assertEqual(self.send(first).status,'superseded')
        self.assertTrue(self.send(new.request(MSG_STATE,body(8))).ok)
        self.assertEqual(self.store.snapshot()['entities']['car-1']['state_seq'],2)

    def test_delayed_and_future_message_rejected(self):
        self.add_node(max_age=.2)
        old=self.pub.request(MSG_STATE,body())
        # Construct a genuinely old session/message, not a new session preceding its own start.
        old=replace(old,started_ns=old.started_ns-3_000_000_000,message=replace(old.message,sent_ts=time.time()-2))
        self.assertEqual(self.send(old).status,'expired')
        future=self.pub.request(MSG_STATE,body())
        future.message.sent_ts=time.time()+5
        self.assertEqual(self.send(future).status,'rejected')
        self.assertEqual(self.store.events,[])

    def test_heartbeat_does_not_refresh_pose(self):
        self.add_node()
        self.assertTrue(self.send(self.pub.request(MSG_STATE,body())).ok)
        self.assertEqual(decide_b(self.store.snapshot()).action,'PROCEED')
        time.sleep(.15)
        self.assertTrue(self.send(self.pub.request(MSG_HEARTBEAT)).ok)
        row=self.store.snapshot()['entities']['car-1']
        self.assertTrue(row['connected']); self.assertTrue(row['stale'])
        self.assertEqual(decide_b(self.store.snapshot()).speed_mps,0)

    def test_destination_and_unknown_sender(self):
        self.add_node()
        self.assertEqual(self.send(self.pub.request(MSG_STATE,body(),dst='other')).status,'rejected')
        self.assertEqual(self.send(Publisher('unknown').request(MSG_STATE,body())).status,'rejected')
        self.assertEqual(self.store.events,[])
        self.assertTrue(self.send(self.pub.request(MSG_STATE,body(),dst='car-2')).ok)

    def test_adapter_failure_retry(self):
        calls=[]
        def sink(event):
            calls.append(event['event_id'])
            if len(calls)==1: raise RuntimeError('temporary failure')
        store=TwinStore(sink=sink)
        self.add_node(apply=store.apply)
        result=self.send(self.pub.request(MSG_STATE,body()))
        self.assertTrue(result.ok)
        self.assertEqual(result.attempts,2)
        self.assertEqual(len(store.events),1)
        self.assertEqual(calls[0],calls[1])

    def test_partial_relay_retry_no_double_apply(self):
        central_store=TwinStore()
        relay_client=ReliableClient(self.reg,self.obs,attempts=1,timeout=.1)
        self.add_node('central',apply=central_store.apply,relay=Relay('central',self.reg,relay_client))
        with socket.socket() as reserved:
            reserved.bind(('127.0.0.1',0)); dead=reserved.getsockname()[1]
            self.reg.upsert(Entity('car-2','127.0.0.1',dead),seen=False)
            req=self.pub.request(MSG_STATE,body())
            self.assertEqual(self.send(req,'central').status,'failed')
        self.assertEqual(len(central_store.events),1)
        self.add_node()
        self.assertTrue(self.send(req,'central').ok)
        self.assertEqual(len(central_store.events),1)
        self.assertEqual(len(self.store.events),1)

    def test_targeted_relay_does_not_update_central(self):
        central_store=TwinStore()
        self.add_node()
        self.add_node('central',apply=central_store.apply,relay=Relay('central',self.reg,self.client))
        self.assertTrue(self.send(self.pub.request(MSG_STATE,body(),dst='car-2'),'central').ok)
        self.assertEqual(len(central_store.events),0)
        self.assertEqual(len(self.store.events),1)

    def test_malformed_rpc_recovery(self):
        _,node=self.add_node()
        with socket.create_connection(('127.0.0.1',node.actual_port),timeout=.5) as sock:
            send_frame(sock,b'{"protocol": "broken"}')
            self.assertEqual(sock.recv(1),b'')
        self.assertTrue(self.send(self.pub.request(MSG_STATE,body())).ok)
        self.assertEqual(self.obs.snapshot()['invalid_request'],1)

    def test_wrong_ack_is_not_success(self):
        _,node=self.add_node()
        node._frame_handler=lambda raw,peer:encode({'protocol':'cm-rpc/1','status':'accepted'})
        self.assertEqual(self.send(self.pub.request(MSG_STATE,body())).status,'failed')

    def test_http_api_and_dashboard(self):
        self.add_node()
        self.send(self.pub.request(MSG_STATE,body()))
        api=self.stack.enter_context(ReadAPI(self.store,self.obs))
        with urlopen(api.url+'/v1/twin') as r:
            self.assertIn('car-1',json.load(r)['entities'])
        with urlopen(api.url+'/v1/traffic') as r:
            self.assertEqual(len(json.load(r)['events']),1)
        with urlopen(api.url+'/metrics') as r:
            self.assertIn('applied',json.load(r)['counters'])
        with urlopen(api.url+'/health') as r:
            self.assertEqual(json.load(r)['status'],'ok')
        with urlopen(api.url+'/') as r:
            self.assertIn(b'Cooperative intersection',r.read())
        with self.assertRaises(HTTPError) as err: urlopen(api.url+'/nope')
        self.assertEqual(err.exception.code,404)

    def test_capture_failure_visible(self):
        with tempfile.TemporaryDirectory() as folder:
            obs=Observability(Path(folder)/'missing'/'events.jsonl')
            obs.event('test')
            self.assertEqual(obs.snapshot()['log_errors'],1)
            api=self.stack.enter_context(ReadAPI(self.store,obs))
            with self.assertRaises(HTTPError) as err: urlopen(api.url+'/health')
            self.assertEqual(err.exception.code,503)

    def test_policy_holds_missing_and_before_clear(self):
        self.assertEqual(decide_b(self.store.snapshot()).action,'HOLD')
        self.add_node()
        self.send(self.pub.request(MSG_STATE,body(2)))
        self.assertEqual(decide_b(self.store.snapshot()).action,'HOLD')

    def test_full_relay_demo(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(run('relay',Path(folder),step_delay=0)['result'],'PASS')

    def test_full_direct_demo(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(run('direct',Path(folder),step_delay=0)['result'],'PASS')


if __name__=='__main__': unittest.main(verbosity=2)
