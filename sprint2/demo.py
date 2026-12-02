"""Reproducible real TCP loopback intersection scenario, no Quanser required."""
from __future__ import annotations
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import time
from urllib.request import urlopen
from registry import Registry, Entity
from reliable import Observability, Publisher, Receiver, Relay, ReliableClient, endpoint
from intersection import TwinStore, decide_b
from api import ReadAPI
from schema import MSG_STATE


def run(mode='relay', output=Path('evidence'), step_delay=.06, serve_seconds=0, api_port=0):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    log_path = output / f'{mode}_events.jsonl'
    log_path.write_text('')
    obs = Observability(log_path)
    reg = Registry()
    twin, local_a, local_b = TwinStore(.65), TwinStore(.65), TwinStore(.65)
    relay_client = ReliableClient(reg, obs, attempts=2, timeout=.15, backoff=.02)
    client = ReliableClient(reg, obs, attempts=3, timeout=1., backoff=.03)
    dropped = set()
    def lose_once(req, status):
        key = (req.session_id,req.message.seq)
        if req.message.sender_id == 'car-1' and status == 'accepted' and not dropped:
            dropped.add(key)
            return True
        return False
    receivers = {
        'car-1': Receiver('car-1',reg,obs,local_a.apply),
        'car-2': Receiver('car-2',reg,obs,local_b.apply,drop_ack=lose_once),
        'central': Receiver('central',reg,obs,twin.apply,
                            relay=Relay('central',reg,relay_client) if mode=='relay' else None)}
    a,b = Publisher('car-1'),Publisher('car-2')
    timeline = []
    with ExitStack() as stack:
        for key,receiver in receivers.items():
            node = stack.enter_context(endpoint(key,reg,receiver))
            reg.upsert(Entity(key,'127.0.0.1',node.actual_port,'central' if key=='central' else 'car'),seen=False)
        api = stack.enter_context(ReadAPI(twin,obs,port=api_port))
        print('Dashboard:',api.url,flush=True)
        def publish(req):
            results = {'central':client.send('central',req)} if mode=='relay' else client.broadcast(req,req.message.sender_id)
            if not all(r.ok for r in results.values()):
                raise RuntimeError(f'delivery failed: {results}')
        y = -2.
        def tick(label):
            nonlocal y
            decision = decide_b(local_b.snapshot())
            if decision.action=='PROCEED':
                y = min(4.,y+.8)
            publish(b.request(MSG_STATE,{'x':0.,'y':y,'yaw':1.57079632679,'speed':decision.speed_mps,
                'decision':decision.action,'reason':decision.reason,'simulation':True,'sim_tick_s':1.0}))
            row = {'step':label,'car_b_y':round(y,2),'action':decision.action,'reason':decision.reason}
            timeline.append(row)
            print(json.dumps(row),flush=True)
            time.sleep(step_delay)
        tick('no telemetry')
        last_x = -6.
        for x in (-4.,-2.,0.,2.,4.,5.,6.,7.,8.,9.):
            publish(a.request(MSG_STATE,{'x':x,'y':0.,'yaw':0.,'speed':x-last_x,'simulation':True,'sim_tick_s':1.0}))
            last_x = x
            tick(f'A x={x:g}')
        assert all(r['action']=='HOLD' and r['car_b_y']==-2. for r in timeline[:5])
        assert all(r['action']=='PROCEED' for r in timeline[5:])
        assert y > 0
        time.sleep(.72)
        tick('A silent / stale')
        assert timeline[-1]['action']=='HOLD' and timeline[-1]['car_b_y']==timeline[-2]['car_b_y']
        # Real HTTP clients exercise the proposed integration surfaces.
        def get(path):
            with urlopen(api.url+path,timeout=2) as response:
                return json.load(response)
        state,traffic,metrics = get('/v1/twin'),get('/v1/traffic'),get('/metrics')
        assert state['entities']['car-1']['stale']
        assert state['entities']['car-2']['pose']['decision']=='HOLD'
        assert len(traffic['events'])==len(timeline)+10
        assert metrics['counters']['retry']>=1
        assert metrics['counters']['ack_dropped_test']==1
        summary={'mode':mode,'simulation_only':True,'transport':'real TCP loopback',
                 'sim_tick_s':1.0,'timeline':timeline,'twin':state,'traffic_event_count':len(traffic['events']),
                 'metrics':metrics,'result':'PASS'}
        (output/f'{mode}_summary.json').write_text(json.dumps(summary,indent=2)+'\n')
        if serve_seconds:
            print(f'Keeping reference dashboard available for {serve_seconds:g}s',flush=True)
            time.sleep(serve_seconds)
    print(f'{mode.upper()} DEMO PASS',flush=True)
    return summary


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode',choices=['relay','direct'],default='relay')
    parser.add_argument('--output',type=Path,default=Path('evidence'))
    parser.add_argument('--step-delay',type=float,default=.06)
    parser.add_argument('--serve-seconds',type=float,default=0)
    parser.add_argument('--api-port',type=int,default=8080)
    args=parser.parse_args()
    run(args.mode,args.output,args.step_delay,args.serve_seconds,args.api_port)
