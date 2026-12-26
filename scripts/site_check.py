"""Read-only preflight. Does not contact a network, open serial devices or print secrets."""
import importlib.util
import json
import os
from pathlib import Path
import sys


def probe():
    def variables(*names):
        return all(bool(os.environ.get(n,'').strip()) for n in names)
    def module(name):
        return importlib.util.find_spec(name) is not None
    serial_ports=None
    if sys.platform=='win32':
        import winreg
        serial_ports=[]
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r'HARDWARE\DEVICEMAP\SERIALCOMM') as key:
                for i in range(winreg.QueryInfoKey(key)[1]):
                    serial_ports.append(winreg.EnumValue(key,i)[1])
        except FileNotFoundError:
            pass
        except OSError:
            serial_ports=None
    elif module('serial'):
        from serial.tools import list_ports
        serial_ports=[p.device for p in list_ports.comports()]
    return dict(scope='Presence only. No authentication, device operations, notification or network probe.',
                python=sys.version.split()[0],
                settings_present=dict(
                    isolated_agentarts=variables('AGENTARTS_JOINT_URL','AGENTARTS_JOINT_KEY'),
                    gateway=variables('AGENTARTS_WORKFLOW_URL','AGENTARTS_RUNTIME_KEY'),
                    home_assistant=variables('SENSEHOME_HA_URL','SENSEHOME_HA_TOKEN'),
                    operator=variables('SENSEHOME_OPERATOR_KEY'),
                    sos_webhook=variables('SENSEHOME_SOS_URL','SENSEHOME_SOS_TOKEN')),
                serial_port_count=len(serial_ports) if serial_ports is not None else None,
                optional_modules={k:module(k) for k in ('serial','cryptography','websockets','numpy','mediapipe','cv2')})


if __name__=='__main__':
    print(json.dumps(probe(),indent=2))
