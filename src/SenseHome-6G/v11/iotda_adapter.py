"""Huawei IoTDA MQTT bench integration using reported shadow state."""

from datetime import datetime, timezone
from decimal import Decimal
import math
import os
import re
import time

from deadline import call_with_timeout
from inventory import entity_metadata
from platform_execution import HAError, NotDispatched, UnknownEntity


def _event_time(value):
    if not isinstance(value, str):
        raise ValueError('missing IoTDA report timestamp')
    return datetime.strptime(value, '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc).timestamp()


class IoTDAAdapter:
    """Expose simple switchable lights and read-only scalar sensors to SenseHome."""

    def __init__(self, config, client=None, *, now=time.time):
        if not isinstance(config, dict) or not isinstance(config.get('devices'), list):
            raise ValueError('IoTDA configuration requires devices')
        self.now = now
        self.max_age = config.get('max_report_age_seconds', 30)
        if type(self.max_age) not in (float, int) or not 0 < self.max_age <= 300:
            raise ValueError('IoTDA max_report_age_seconds must be within (0, 300]')
        self.devices = {}
        remote_ids = set()
        for row in config['devices']:
            if not isinstance(row, dict) or any(not isinstance(row.get(field), str) or not row[field].strip()
                    for field in ('entity_id', 'device_id', 'service_id', 'property', 'room', 'name')):
                raise ValueError('invalid IoTDA device configuration')
            entity_id = row['entity_id']
            remote = row['device_id'], row['service_id'], row['property']
            if (not re.fullmatch(r'(?:light|sensor)\.[a-z0-9_]+', entity_id)
                    or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', row['device_id'])
                    or entity_id in self.devices or remote in remote_ids):
                raise ValueError('invalid or duplicate IoTDA entity mapping')
            if entity_id.startswith('light.') and (not isinstance(row.get('command'), str) or not row['command']):
                raise ValueError('IoTDA lights require a product-model command')
            if 'state_version_property' in row:
                version_field = row['state_version_property']
                if (not entity_id.startswith('light.') or not isinstance(version_field, str)
                        or not 0 < len(version_field.strip()) <= 64 or version_field == row['property']):
                    raise ValueError('IoTDA light state version must be a distinct product-model property')
            self.devices[entity_id] = row.copy()
            remote_ids.add(remote)
        self.client = client if client is not None else HuaweiIoTDAClient(config)

    def catalog(self):
        return [{**entity_metadata(entity, row), 'entity_id': entity, 'kind': 'light', 'available': True,
                 'capabilities': {'supported_services': ['light.turn_on', 'light.turn_off'],
                                  'brightness_supported': False}}
                for entity, row in self.devices.items() if entity.startswith('light.')]

    def read_inventory(self):
        return [dict(**self.get_state(entity), room=row['room'], name=row['name'])
                for entity, row in self.devices.items()]

    def _device(self, entity_id):
        try:
            return self.devices[entity_id]
        except KeyError as exc:
            raise UnknownEntity('unmapped IoTDA entity') from exc

    def get_state(self, entity_id):
        row = self._device(entity_id)
        response = self.client.read_shadow(row['device_id'])
        groups = getattr(response, 'shadow', None)
        if getattr(response, 'device_id', None) != row['device_id'] or not isinstance(groups, list):
            raise HAError('invalid IoTDA shadow response')
        matches = [group for group in groups if getattr(group, 'service_id', None) == row['service_id']]
        unavailable = dict(entity_id=entity_id, state='unavailable', attributes={}, last_updated='unavailable')
        if len(matches) != 1:
            return unavailable
        reported = getattr(matches[0], 'reported', None)
        properties = getattr(reported, 'properties', None)
        raw_time = getattr(reported, 'event_time', None)
        try:
            age = self.now() - _event_time(raw_time)
        except ValueError:
            return unavailable
        if not 0 <= age <= self.max_age or not isinstance(properties, dict):
            return unavailable
        value = properties.get(row['property'])
        attributes = {'platform_adapter': 'huawei-iotda-reported'}
        if entity_id.startswith('light.'):
            if type(value) is not bool:
                return unavailable
            state = 'on' if value else 'off'
            attributes.update(supported_services=['light.turn_on', 'light.turn_off'], brightness_supported=False)
        elif (isinstance(value, str) and value.strip()
              or type(value) is int
              or type(value) is float and math.isfinite(value)
              or isinstance(value, Decimal) and value.is_finite()):
            state = str(value)
            if isinstance(row.get('unit_of_measurement'), str):
                attributes['unit_of_measurement'] = row['unit_of_measurement']
        else:
            return unavailable
        state_id = raw_time
        if 'state_version_property' in row:
            state_id = properties.get(row['state_version_property'])
            if not isinstance(state_id, str) or not re.fullmatch(r'[a-f0-9]{32}', state_id):
                return unavailable
        return dict(entity_id=entity_id, state=state, attributes=attributes, last_updated=state_id,
                    report_event_time=raw_time)

    def get_state_with_timeout(self, entity_id, timeout):
        return call_with_timeout(self.get_state, timeout, entity_id)

    def validate_action(self, entity_id, service, data, state=None):
        if not entity_id.startswith('light.') or service not in ('light.turn_on', 'light.turn_off') or data != {}:
            raise NotDispatched('IoTDA action not mapped or not permitted')
        state = self.get_state(entity_id) if state is None else state
        if state.get('entity_id') != entity_id or state.get('state') not in ('on', 'off'):
            raise NotDispatched('IoTDA state must be independently readable')
        try:
            age = self.now() - _event_time(state.get('report_event_time', state.get('last_updated')))
        except ValueError as exc:
            raise NotDispatched('IoTDA report timestamp is unavailable') from exc
        if not 0 <= age <= self.max_age:
            raise NotDispatched('IoTDA report is stale')

    def call_service(self, entity_id, service, data):
        return self.call_service_checked(entity_id, service, data, state=None,
                                         authorization_expires_at=None, now=self.now)

    def call_service_checked(self, entity_id, service, data, *, state, authorization_expires_at, now):
        self.validate_action(entity_id, service, data, state)
        if authorization_expires_at is not None and now() >= authorization_expires_at:
            raise NotDispatched('IoTDA authorization expired before send')
        row = self._device(entity_id)
        response = self.client.send(row['device_id'], row['service_id'], row['command'],
                                    {row.get('command_parameter', row['property']): service == 'light.turn_on'})
        device_response = getattr(response, 'response', None)
        result_code = device_response.get('result_code', 0) if isinstance(device_response, dict) else 0
        if (not getattr(response, 'command_id', None) or getattr(response, 'error_code', None)
                or type(result_code) is not int or result_code != 0):
            raise HAError('IoTDA command completion is not determined')
        return response.command_id

    @staticmethod
    def accepts_verification(state, baseline, dispatched_at):
        if baseline is None or dispatched_at is None:
            return False
        try:
            return _event_time(state.get('report_event_time', state.get('last_updated'))) > max(
                _event_time(baseline.get('report_event_time', baseline.get('last_updated'))), dispatched_at)
        except ValueError:
            return False


class HuaweiIoTDAClient:
    def __init__(self, config):
        try:
            from huaweicloudsdkcore.auth.credentials import BasicCredentials
            from huaweicloudsdkcore.http.http_config import HttpConfig
            from huaweicloudsdkiotda.v5 import (
                CreateCommandRequest, DeviceCommandRequest, IoTDAClient, ShowDeviceShadowRequest,
            )
            from huaweicloudsdkiotda.v5.region.iotda_region import IoTDARegion
        except ImportError as exc:
            raise ValueError('IoTDA mode requires huaweicloudsdkiotda') from exc
        access = os.environ.get('HUAWEICLOUD_SDK_AK')
        secret = os.environ.get('HUAWEICLOUD_SDK_SK')
        if not access or not secret or not config.get('project_id') or not config.get('region'):
            raise ValueError('set Huawei SDK credentials privately and specify IoTDA region/project')
        credentials = BasicCredentials(access, secret, config['project_id'])
        try:
            endpoint = IoTDARegion.static_fields[config['region']].endpoints[0]
        except (KeyError, TypeError, IndexError) as exc:
            raise ValueError('IoTDA region is missing from the installed Huawei SDK') from exc
        self.instance_id = config.get('instance_id')
        self._read_type = ShowDeviceShadowRequest
        self._command_type = CreateCommandRequest
        self._body_type = DeviceCommandRequest
        self.client = (IoTDAClient.new_builder()
                       .with_endpoint(endpoint)
                       .with_credentials(credentials)
                       .with_http_config(HttpConfig(timeout=(3, 21), retry_times=0)).build())

    def read_shadow(self, device):
        return self.client.show_device_shadow(self._read_type(device_id=device, instance_id=self.instance_id))

    def send(self, device, service, command, params):
        body = self._body_type(service_id=service, command_name=command, paras=params)
        return self.client.create_command(self._command_type(device_id=device, instance_id=self.instance_id, body=body))
