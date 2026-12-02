"""Run a separate simulated car or central service using a shared static registry.
No physical hardware or QLabs actuation; Ctrl-C stops cleanly.
"""
from __future__ import annotations
import argparse
from contextlib import ExitStack
from pathlib import Path
import time
from api import ReadAPI
from intersection import TwinStore, decide_b
from registry import Registry
from reliable import Observability, Publisher, Receiver, Relay, ReliableClient, endpoint
from schema import MSG_STATE


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('role',choices=['central','car-1','car-2'])
    p.add_argument('--registry',type=Path,default=Path('registry.sprint2.example.json'))
    p.add_argument('--mode',choices=['direct','relay'],default='relay')
    p.add_argument('--duration',type=float,default=20,help='seconds; 0 means until Ctrl-C')
    p.add_argument('--interval',type=float,default=.2)
    p.add_argument('--bind-host',default='127.0.0.1')
    p.add_argument('--api-host',default='127.0.0.1')
    p.add_argument('--api-port',type=int,default=8080)
    p.add_argument('--output',type=Path,default=Path('run_logs'))
    args=p.parse_args()
    if args.duration<0 or args.interval<=0: p.error('duration must be nonnegative; interval positive')
    reg=Registry.from_file(args.registry)
    if {e.entity_id for e in reg.all()} != {'car-1','car-2','central'}:
        p.error('registry must contain exactly central, car-1 and car-2')
    args.output.mkdir(parents=True,exist_ok=True)
    obs=Observability(args.output/f'{args.role}.jsonl')
    store=TwinStore(stale_after=1.0)
    relay_client=ReliableClient(reg,obs,attempts=2,timeout=.15,backoff=.02)
    client=ReliableClient(reg,obs,attempts=3,timeout=1.0,backoff=.03)
    relay=Relay('central',reg,relay_client) if args.role=='central' and args.mode=='relay' else None
    receiver=Receiver(args.role,reg,obs,store.apply,relay=relay)
    pub=Publisher(args.role)
    own=reg.get(args.role)
    x,y=-4.,-2.
    def send(data):
        req=pub.request(MSG_STATE,data)
        results={'central':client.send('central',req)} if args.mode=='relay' else client.broadcast(req,args.role)
        if not all(r.ok for r in results.values()):
            print('Delivery incomplete:',results,flush=True)
            return False
        return True
    with ExitStack() as stack:
        stack.enter_context(endpoint(args.role,reg,receiver,host=args.bind_host,port=own.port))
        if args.role=='central':
            api=stack.enter_context(ReadAPI(store,obs,host=args.api_host,port=args.api_port))
            print('Reference dashboard / API:',api.url,flush=True)
        print(f'{args.role} listening {args.bind_host}:{own.port} ({args.mode}, simulation only)',flush=True)
        start=time.monotonic()
        try:
            while not args.duration or time.monotonic()-start<args.duration:
                if args.role=='car-1':
                    speed=2.0 if x<8. else 0.
                    send({'x':x,'y':0.,'yaw':0.,'speed':speed,'simulation':True})
                    x=min(8.,x+speed*args.interval)
                elif args.role=='car-2':
                    decision=decide_b(store.snapshot())
                    speed=decision.speed_mps if y<4. else 0.
                    action=decision.action if y<4. else 'HOLD'
                    reason=decision.reason if y<4. else 'simulation_complete'
                    # Incomplete delivery freezes local simulated movement until next tick.
                    next_y=min(4.,y+speed*args.interval)
                    if send({'x':0.,'y':next_y,'yaw':1.57079632679,'speed':speed,
                             'decision':action,'reason':reason,'simulation':True}):
                        y=next_y
                    print(f'Car B {action}: {reason}, y={y:.2f}',flush=True)
                time.sleep(args.interval)
        except KeyboardInterrupt:
            pass
    print('Final counters:',obs.snapshot(),flush=True)


if __name__=='__main__': main()
