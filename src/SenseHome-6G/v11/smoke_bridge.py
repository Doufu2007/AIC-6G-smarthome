"""Read-only virtual smoke detector bridge. No external emergency dispatch."""
import argparse
import hashlib
from http.client import HTTPConnection
import json
import os
import time
import uuid

from iotda_adapter import HuaweiIoTDAClient, _event_time


class SmokeMonitor:
    def __init__(self, device):
        self.device = device
        self.last = 0
        self.active = False

    def ingest(self, shadow, now, deliver):
        if getattr(shadow, 'device_id', None) != self.device:
            raise ValueError('wrong virtual device')
        groups = [s for s in shadow.shadow if s.service_id == 'smokeDetector']
        if len(groups) != 1:
            raise ValueError('missing or ambiguous smoke report')
        record = groups[0].reported
        stamp = _event_time(record.event_time)
        if not 0 <= now - stamp <= 30 or stamp <= self.last:
            return False
        alarm = record.properties.get('alarm')
        if type(alarm) is not int or alarm not in (0, 1):
            raise ValueError('invalid alarm')
        new = bool(alarm and not self.active)
        if new:
            event = hashlib.sha256((self.device + ':' + record.event_time).encode()).hexdigest()
            deliver(dict(event_id=event, area_id='虚拟家庭',
                         report=dict(serviceId='smokeDetector', data=dict(alarm=alarm))))
        self.last, self.active = stamp, bool(alarm)
        return new


def deliver_local(payload):
    conn = HTTPConnection('127.0.0.1', 8765, timeout=5)
    try:
        conn.request('POST', '/api/v1/care/replay', json.dumps(payload), {
            'Authorization': 'Bearer ' + os.environ['SENSEHOME_OPERATOR_KEY'],
            'X-SenseHome-Session': uuid.uuid4().hex, 'Content-Type': 'application/json'})
        response = conn.getresponse()
        if response.status != 200 or json.load(response).get('type') != 'fire':
            raise RuntimeError('local inbox did not acknowledge event')
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--samples', type=int, choices=range(1, 61), default=1)
    parser.add_argument('--agent', action='store_true', help='Opt into one potentially billable SOP query')
    args = parser.parse_args()
    config = {k: os.environ['IOTDA_' + k.upper()] for k in ('project_id', 'region', 'instance_id')}
    monitor = SmokeMonitor(os.environ['IOTDA_VIRTUAL_DEVICE_ID'])
    if not os.environ.get('SENSEHOME_OPERATOR_KEY'):
        parser.error('missing local operator key')
    client = HuaweiIoTDAClient(config)
    queried = False
    for index in range(args.samples):
        if index:
            time.sleep(5)
        if monitor.ingest(client.read_shadow(monitor.device), time.time(), deliver_local):
            print('Simulated inbox accepted event', flush=True)
            if args.agent and not queried:
                from agentarts import AgentArtsWorkflow
                queried = True
                agent = AgentArtsWorkflow(os.environ['AGENTARTS_WORKFLOW_URL'],
                                         os.environ['AGENTARTS_RUNTIME_KEY'], mode='agent', timeout=10)
                try:
                    result = agent('仅解释模拟求助超时未确认的照护预案，不通知、不操作设备。', '')
                    print('Read-only SOP verified:', result.get('actions') == []
                          and 'SOP-002' in result.get('rule_refs', []))
                except Exception as error:
                    print('Advisory unavailable:', type(error).__name__)


if __name__ == '__main__':
    main()
