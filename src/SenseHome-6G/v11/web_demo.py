"""Serve the SenseHome competition demo and its restricted AgentArts tools."""

import argparse
from contextlib import closing, contextmanager
from hashlib import sha256
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from urllib.parse import parse_qs, unquote, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from agentarts import validated_snapshot, AgentArtsWorkflow, build_household_context, cloud_provenance
from care import CareStore, voice_help_requested
from catalog_planner import catalog_rules, local_command_without_privacy_prefix, request_privacy_mode, spoken_integer
from checklist import (
    build_care_advisory,
    evaluate_cloud_candidate,
    get_rules_catalog,
    plan_local_checklist,
)
from cli import DEFAULT_CATALOG, DEFAULT_STATES, load
from controller import Controller, SoftwareClient
from deepseek import DeepSeekError, DeepSeekPlanner, LocalModelPlanner
from ha_registry import HomeAssistantRegistry
from home_assistant_care_monitor import HomeAssistantCareMonitor
from household_intents import (
    IntentError, explicit_automation, local_time_at, parse_local_intent, resolve_intent,
    resolve_observation_trigger, validate_control_grounding, validate_query_grounding,
)
from inventory import DeviceInventory, demo_household, entity_metadata, room_names
from mcp_server import SenseHomeMCPServer
from native_ha_adapter import NativeHAAdapter
from platform_execution import HAClient, HAError
from proposal import canonical, state_identity
from scheduler import LightScheduler
from sensing_runtime import PositionVerifier, cover_receipt_feedback, sensing_report


LOG = logging.getLogger(__name__)
STATIC = {'/': ('index.html', 'text/html'), '/style.css': ('style.css', 'text/css'),
          '/app.js': ('app.js', 'text/javascript')}
SESSION = re.compile(r'[A-Za-z0-9_-]{12,128}\Z')
STUDY_SCENE = frozenset(('我想在书房看书', '我要在书房看书', '我想在书房阅读', '开启书房阅读模式'))


class DemoApp:
    def __init__(self, directory, operator_key, tool_key, *, workflow=None, ha_url=None, ha_token=None, csi_csv=None,
                 csi_room=None, csi_observations=None, csi_versions=None, csi_position_sensors=None,
                 csi_auto_rollback=False, deepseek=None, local_model=None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        if not operator_key or not tool_key or operator_key == tool_key:
            raise ValueError('Operator and tool credentials must be distinct and nonempty')
        if sum(planner is not None for planner in (workflow, deepseek, local_model)) > 1:
            raise ValueError('Select one household planner')
        self.joint_reader = None
        self.operator_key, self.tool_key, self.workflow = operator_key, tool_key, workflow
        self.intent_model = local_model if local_model is not None else deepseek
        self.intent_model_source = 'local_model' if local_model is not None else 'deepseek'
        self.csi_csv = csi_csv
        self.csi_room = csi_room
        self.csi_observations = csi_observations
        self.csi_versions = csi_versions
        self.csi_position_verifier = None
        self.csi_auto_rollback = csi_auto_rollback
        if csi_auto_rollback and csi_position_sensors is None:
            raise ValueError('CSI automatic rollback requires independent position sensors')
        if csi_position_sensors is not None and (not ha_url or csi_observations is None or csi_versions is None):
            raise ValueError('CSI position verification requires Home Assistant, live observations and model versions')
        self.contexts = {}
        self.context_lock = threading.Lock()
        self.pending_clarifications = {}
        self.recent_targets = {}
        self.ha_client = None
        self.ha_registry = None
        self.ha_static_catalog = None
        self.db_path = self.directory / 'web.sqlite'
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS web_owners (kind TEXT, id TEXT, owner TEXT, PRIMARY KEY(kind,id))')
            db.execute('''CREATE TABLE IF NOT EXISTS web_batches (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, created REAL NOT NULL, plan TEXT NOT NULL
            )''')
            db.execute('''CREATE TABLE IF NOT EXISTS web_auto_lights (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, fingerprint TEXT NOT NULL
            )''')
            db.execute('''CREATE TABLE IF NOT EXISTS web_csi_receipts (
                request_id TEXT NOT NULL, ordinal INTEGER NOT NULL, evidence TEXT NOT NULL,
                PRIMARY KEY (request_id, ordinal)
            )''')
        catalog_file = self.directory / 'catalog.json'
        if ha_url:
            if not ha_token:
                raise ValueError('Set SENSEHOME_HA_TOKEN for Home Assistant mode')
            ha = HAClient(ha_url, ha_token)
            self.ha_client = ha
            if csi_position_sensors is not None:
                self.csi_position_verifier = PositionVerifier(csi_position_sensors, ha.get_state_with_timeout)
            rooms_file = self.directory / 'rooms.json'
            rooms = load(rooms_file) if rooms_file.is_file() else {}
            registry_file = self.directory / 'ha_registry.json'
            if registry_file.is_file():
                registry_settings = load(registry_file)
                if not isinstance(registry_settings, dict) or set(registry_settings) - {'control_entities'}:
                    raise ValueError('ha_registry.json accepts only control_entities')
                control_entities = registry_settings.get('control_entities', [])
                if (not isinstance(control_entities, list) or
                        not all(isinstance(value, str) and re.fullmatch(r'[a-z_]+\.[a-z0-9_]+', value)
                                for value in control_entities)):
                    raise ValueError('Home Assistant control_entities must be a list of entity IDs')
                try:
                    HomeAssistantRegistry.require_dependency()
                except ImportError as exc:
                    raise ValueError('Home Assistant registry requires websockets >= 15, < 17') from exc
                self.ha_registry = HomeAssistantRegistry(ha_url, ha_token)
            adapter = NativeHAAdapter(ha, rooms=rooms, registry=self.ha_registry)
            if catalog_file.is_file():
                self.ha_static_catalog = load(catalog_file)
            if self.ha_registry is not None:
                adapter.control_allowlist = frozenset(control_entities)
            catalog = self.ha_static_catalog if self.ha_static_catalog is not None else adapter.discover_catalog()
            if self.ha_static_catalog is not None:
                catalog = [{**row, **entity_metadata(row['entity_id'], row, rooms=rooms)}
                           for row in catalog]
            self.controller = Controller(self.directory, catalog, adapter, mode='home-assistant')
            self.inventory = DeviceInventory(self.controller, ha_client=ha, rooms=rooms, registry=self.ha_registry)
        else:
            states_file = self.directory / 'software_states.json'
            catalog, states, extra = demo_household(load(catalog_file) if catalog_file.is_file() else DEFAULT_CATALOG,
                                                    load(states_file) if states_file.is_file() else DEFAULT_STATES)
            self.controller = Controller(self.directory, catalog, SoftwareClient(states, states_file, seed_missing=True))
            self.inventory = DeviceInventory(self.controller, extra_states=extra)
        self.scheduler = LightScheduler(
            self.directory / 'schedules.sqlite', self.controller, read_state=self.inventory.get_device_state,
        )
        self.care = CareStore(self.directory / 'care.sqlite')
        self.care_monitor = None
        care_sources_file = self.directory / 'care_sources.json'
        if self.ha_client is not None and care_sources_file.is_file():
            self.care_monitor = HomeAssistantCareMonitor(
                self.directory / 'care-monitor.sqlite', self.care, self.ha_client,
                load(care_sources_file))
        self.mcp = SenseHomeMCPServer(self)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.db_path)
        try:
            with db:
                yield db
        finally:
            db.close()

    def bind(self, kind, key, owner):
        with self.db() as db:
            db.execute('INSERT OR IGNORE INTO web_owners VALUES (?,?,?)', (kind, key, owner))
            row = db.execute('SELECT owner FROM web_owners WHERE kind=? AND id=?', (kind, key)).fetchone()
            if row != (owner,):
                raise PermissionError('resource belongs to another session')

    def owns(self, kind, key, owner):
        with self.db() as db:
            row = db.execute('SELECT owner FROM web_owners WHERE kind=? AND id=?', (kind, key)).fetchone()
        return row == (owner,)

    @contextmanager
    def workflow_context(self, owner, text):
        key = secrets.token_urlsafe(24)
        with self.context_lock:
            self.contexts[key] = (owner, text)
        try:
            yield key
        finally:
            with self.context_lock:
                self.contexts.pop(key, None)

    def get_context(self, key):
        with self.context_lock:
            return self.contexts.get(key) if isinstance(key, str) else None

    @staticmethod
    def card(result, source):
        payload = result['payload']
        fields = ('status', 'proposal_id', 'digest', 'expires_at')
        out = {**{key: result[key] for key in fields if key in result},
               'actions': payload['actions'], 'reason': payload['reason'], 'source': source}
        metadata = result.get('metadata') if isinstance(result.get('metadata'), dict) else {}
        if metadata.get('checklist'):
            out['checklist'] = metadata['checklist']
            if metadata['checklist'].get('rule_refs'):
                out['rule_refs'] = metadata['checklist']['rule_refs']
        if metadata.get('trace'):
            out['trace'] = metadata['trace']
        return out

    @staticmethod
    def _is_structured_candidate(candidate):
        if not isinstance(candidate, dict):
            return False
        if candidate.get('result_kind') == 'read_only_report':
            return True
        return bool(set(candidate) & {'checklist', 'intent_type', 'agent_role', 'rule_refs', 'tools_used'})

    @staticmethod
    def _local_trace(text, privacy, source, role, guard_status, rule_refs=None, started=None):
        elapsed = round((time.perf_counter() - started) * 1000, 2) if started is not None else 0.0
        refs = list(rule_refs or ())
        return {
            'agentarts_session_id': None,
            'agent_role': role,
            'privacy_policy': privacy,
            'guard_status': guard_status,
            'timing_ms': {'cloud_ms': 0.0, 'guard_ms': elapsed, 'total_ms': elapsed},
            'steps': [
                {
                    'stage': 'privacy_gate',
                    'label': '边缘隐私分级',
                    'status': 'bypassed_local' if privacy != 'standard' else 'passed',
                    'detail': f'策略={privacy}' + ('（本地拦截，零云端调用）' if privacy != 'standard' else '（标准请求）'),
                },
                {
                    'stage': 'router',
                    'label': '意图路由',
                    'status': 'completed',
                    'detail': f'路由至 {role}（来源：{source}）',
                },
                {
                    'stage': 'knowledge',
                    'label': '家庭约定 / 规则命中',
                    'status': 'hit' if refs else 'none',
                    'detail': '命中：' + ', '.join(refs) if refs else '直接语法/设备目录匹配',
                },
                {
                    'stage': 'edge_guardrail',
                    'label': '边缘安全护栏校验',
                    'status': guard_status,
                    'detail': f'耗时 {elapsed} ms · 需人工显式确认',
                },
            ],
        }

    def owned_proposal(self, proposal_id, owner, *, context=None):
        if not self.owns('proposal', proposal_id, owner):
            raise PermissionError('proposal belongs to another session')
        if context is not None and not self.owns('workflow_proposal', proposal_id, context):
            raise PermissionError('proposal belongs to another workflow invocation')
        with closing(sqlite3.connect(self.controller.proposals.path)) as db:
            row = db.execute('SELECT card FROM proposals WHERE id=?', (proposal_id,)).fetchone()
        if row is None:
            raise KeyError(proposal_id)
        result = json.loads(row[0])
        return self.card({**result, 'status': 'awaiting_confirmation'},
                         result['metadata']['route']['backend'])

    @staticmethod
    def clarify(code, reason, source='local-rules'):
        return dict(status='clarification', code=code, actions=[], reason=reason, source=source)

    @staticmethod
    def normalized(text):
        return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text)).strip('。.!?')

    def device_candidates(self, fragment):
        return [device for device in self.inventory.list_devices() if any(
            self.normalized(name) == fragment for name in
            [device['name'], *device['aliases'], device['room'] + device['name'],
             device['room'] + '的' + device['name']])]

    @staticmethod
    def _strip_no_upload_prefix(text):
        return local_command_without_privacy_prefix(text)

    def _device_state_card(self, device, text, privacy, started):
        state = self.inventory.get_device_state(device['entity_id'])
        return dict(status='device_state', actions=[], source=device['source'], device=device, state=state,
                    rule_refs=['RULE-003'],
                    trace=self._local_trace(text, privacy, device['source'], 'inspection-agent',
                                            'verified_read_only', rule_refs=['RULE-003'], started=started))

    def resolve_household_intent(self, text, owner, intent, *, source, cloud_trace=None, references=None, untrusted=False):
        try:
            candidate, expected, trigger = resolve_intent(
                intent, self.inventory, self.controller, references=references, scoped=references is not None,
                allow_batches=not untrusted and source == 'local-intent' and intent.get('kind') == 'control',
            )
            if untrusted:
                if source == 'agentarts' and references is not None and intent['kind'] == 'control':
                    candidate = self._ground_household_control(text, candidate, expected)
                else:
                    validate_control_grounding(text, candidate['actions'], self.controller, expected)
                if source in ('deepseek', 'local_model') and intent['kind'] == 'query':
                    validate_query_grounding(text, candidate, self.inventory)
            elif len(candidate['actions']) > 8:
                return self.prepare_batches(text, owner, candidate, expected)
            if intent['kind'] == 'automation':
                actions = candidate['actions']
                if source != 'local-intent' or not actions:
                    raise IntentError('请在本地确认明确的定时动作。')
                if set(trigger) == {'type', 'seconds'} and trigger['type'] == 'delay':
                    task = (self.scheduler.prepare_action(actions[0], delay_seconds=trigger['seconds'])
                            if len(actions) == 1 else
                            self.scheduler.prepare_actions(actions, delay_seconds=trigger['seconds']))
                    timing = f'确认后 {trigger["seconds"]} 秒执行。'
                elif len(actions) != 1:
                    raise IntentError('请为每个状态触发或钟点任务指定一个设备动作。')
                elif trigger.get('type') == 'local_time':
                    zone = ZoneInfo(os.environ.get('SENSEHOME_TIME_ZONE', 'Asia/Shanghai'))
                    moment = local_time_at(trigger, self.scheduler.now(), zone)
                    task = self.scheduler.prepare_action(actions[0], execute_at=moment.timestamp())
                    timing = f'将在 {moment.isoformat(timespec="minutes")}（{zone.key}）执行。'
                elif trigger.get('type') == 'state_event':
                    selected = resolve_observation_trigger(trigger, self.inventory)
                    task = self.scheduler.prepare_action(
                        actions[0], trigger={key: selected[key] for key in ('entity_id', 'target_state')},
                    )
                    timing = f'确认后监听 {selected["room"]}·{selected["name"]} 的状态变化，有效期 7 天。'
                else:
                    raise IntentError('请给出明确的延时或家庭当地时间。')
                self.bind('schedule', task['schedule_id'], owner)
                return {**task, 'actions': actions, 'reason': timing, 'source': 'scheduler'}
            if source in ('deepseek', 'local_model'):
                candidate['agent_role'] = source
            card = evaluate_cloud_candidate(
                text, candidate, self.controller, self.inventory, source=source, cloud_trace=cloud_trace,
                expected_dependencies=expected if candidate['actions'] else None,
            )
            if card.get('status') == 'awaiting_confirmation':
                self.bind('proposal', card['proposal_id'], owner)
            return card
        except (ValueError, ZoneInfoNotFoundError) as exc:
            result = self.clarify('needs_clarification', str(exc) if isinstance(exc, IntentError)
                                  else '参数无效、超出允许范围或当前家庭时区不可用。', source)
            if isinstance(exc, IntentError) and exc.candidates:
                result['options'] = [{'name': item['name'], 'room': item['room']} for item in exc.candidates]
                if not untrusted and 1 < len(exc.candidates) <= 8 and references is None and not any(
                        selector.get('ref') for selector in
                        (step['select'] for step in intent.get('steps', ()))):
                    self._save_clarification(owner, text, intent, exc.candidates, source)
            if isinstance(exc, IntentError) and exc.batches:
                result['batches'] = exc.batches
            return result

    def prepare_batches(self, text, owner, candidate, expected):
        if not 9 <= len(candidate['actions']) <= 64:
            raise IntentError('同一组最多操作 64 台设备，请按区域拆分。')
        key = secrets.token_hex(16)
        actions = candidate['actions']
        groups = [actions[index:index + 8] for index in range(0, len(actions), 8)]
        plan = dict(text=text, groups=groups, snapshot=expected, catalog=self.controller.catalog,
                    checklist=candidate['checklist'], cards={}, requests={}, confirmed=[])
        with self.db() as db:
            db.execute('DELETE FROM web_batches WHERE created<=?', (time.time() - 600,))
            db.execute('INSERT INTO web_batches VALUES (?,?,?,?)', (key, owner, time.time(), canonical(plan)))
        return dict(status='batch_review', batch_id=key, source='local-intent',
                    reason=f'已规划 {len(groups)} 批。每一批都需单独确认。',
                    batches=[self.describe_batch(group) for group in groups],
                    checklist={'preserved': self.describe_batch(candidate['checklist']['preserved'])}, actions=[])

    def describe_batch(self, actions):
        catalog = {entry['entity_id']: entry for entry in self.controller.catalog}
        return [{**action, 'room': catalog[action['entity_id']]['room'], 'name': catalog[action['entity_id']]['name']}
                for action in actions if action['entity_id'] in catalog]

    @staticmethod
    def _find_batch(db, key, owner):
        row = db.execute('SELECT created,plan FROM web_batches WHERE id=? AND owner=?', (key, owner)).fetchone()
        if row is None:
            raise KeyError(key)
        if time.time() - row[0] >= 600:
            raise ValueError('分批计划已过期，请重新生成。')
        return json.loads(row[1])

    def open_batch(self, key, index, owner):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            plan = self._find_batch(db, key, owner)
            if index != len(plan['confirmed']) or index >= len(plan['groups']):
                raise ValueError('请按顺序逐批确认。')
            if str(index) in plan['requests']:
                raise ValueError('这一批已开始确认。请使用原请求重试或核对设备状态。')
            if canonical(self.controller.catalog) != canonical(plan['catalog']):
                raise ValueError('设备目录发生变化，请重新生成分批计划。')
            checked = {entity for entity in plan['snapshot'] if entity not in
                       {action['entity_id'] for group in plan['groups'][:index] for action in group}}
            fresh = self.controller.snapshot(checked)
            if state_identity(fresh) != state_identity({entity: plan['snapshot'][entity] for entity in checked}):
                raise ValueError('尚未执行的设备状态发生变化，请重新生成分批计划。')
            # The same batch may be reopened, but only the most recent card is eligible for confirmation.
            candidate = dict(result_kind='proposal', actions=plan['groups'][index], reason=f'确认第 {index + 1} 批。',
                             checklist=plan['checklist'])
            card = evaluate_cloud_candidate(plan['text'], candidate, self.controller, self.inventory,
                                            source='local-intent', expected_dependencies=fresh)
            if card.get('status') == 'awaiting_confirmation':
                plan['cards'][str(index)] = card['proposal_id']
                db.execute('UPDATE web_batches SET plan=? WHERE id=?', (canonical(plan), key))
        if card.get('status') == 'awaiting_confirmation':
            card.update(batch_id=key, batch_index=index, total_batches=len(plan['groups']))
        return card

    def confirm_batch(self, key, index, body, owner):
        if (set(body) != {'proposal_id', 'digest', 'request_id', 'confirmed'} or body['confirmed'] is not True
                or not isinstance(body['request_id'], str) or not 0 < len(body['request_id']) <= 128):
            raise ValueError('explicit confirmation required')
        slot = str(index)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            plan = self._find_batch(db, key, owner)
            if plan['cards'].get(slot) != body['proposal_id'] or index > len(plan['confirmed']):
                raise ValueError('请打开当前批次并核对最新检查单。')
            if slot in plan['requests'] and plan['requests'][slot] != [body['request_id'], body['digest']]:
                raise ValueError('该批次已绑定原确认请求。')
            if index < len(plan['confirmed']):
                receipt = self.controller.receipt(body['request_id'])
                if receipt is None:
                    raise ValueError('该批次回执暂不可用。')
                receipt = {**receipt, 'duplicate': True}
            else:
                with closing(sqlite3.connect(self.controller.proposals.path)) as proposals:
                    card = proposals.execute('SELECT digest FROM proposals WHERE id=?', (body['proposal_id'],)).fetchone()
                if card != (body['digest'],):
                    raise ValueError('批次检查单摘要不匹配。')
                db.execute('INSERT OR IGNORE INTO web_owners VALUES (?,?,?)', ('receipt', body['request_id'], owner))
                row = db.execute('SELECT owner FROM web_owners WHERE kind=? AND id=?',
                                 ('receipt', body['request_id'])).fetchone()
                if row != (owner,):
                    raise PermissionError('receipt belongs to another session')
                plan['requests'][slot] = [body['request_id'], body['digest']]
                db.execute('UPDATE web_batches SET plan=? WHERE id=?', (canonical(plan), key))
                receipt = None
        if receipt is None:
            receipt = self.controller.confirm(body)
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                plan = self._find_batch(db, key, owner)
                if receipt['status'] == 'succeeded' and len(plan['confirmed']) == index:
                    plan['confirmed'].append(body['request_id'])
                    db.execute('UPDATE web_batches SET plan=? WHERE id=?', (canonical(plan), key))
        next_index = len(plan['confirmed'])
        return {**receipt, 'batch_id': key, 'batch_index': index, 'total_batches': len(plan['groups']),
                'batches_completed': next_index, 'next_batch_index': (
                    next_index if receipt['status'] == 'succeeded' and next_index < len(plan['groups']) else None)}

    def _save_clarification(self, owner, text, intent, options, source):
        with self.context_lock:
            now = time.monotonic()
            self.pending_clarifications = {
                key: value for key, value in self.pending_clarifications.items() if value[0] > now
            }
            if len(self.pending_clarifications) < 128:
                self.pending_clarifications[owner] = (now + 120, text, intent, options, source)

    def _continue_clarification(self, text, owner):
        value = self.normalized(text)
        match = re.fullmatch(r'(?:就|选)?第([一二三四五六七八1-8])(?:个|盏|台)', value)
        with self.context_lock:
            pending = self.pending_clarifications.pop(owner, None)
        if pending is None or time.monotonic() >= pending[0]:
            return self.clarify('needs_clarification', '选项已过期，请重述原指令。') if match else None
        _, original, intent, options, source = pending
        if match:
            choice = int(match[1]) if match[1].isdigit() else '一二三四五六七八'.index(match[1]) + 1
            matches = options[choice - 1:choice]
        else:
            label = re.sub(r'那(?:一)?(?:个|盏|台)$', '', re.sub(r'^(?:我选|就选|选|就)', '', value))
            matches = [item for item in options if label in {
                self.normalized(name) for name in [item['name'], *item.get('aliases', ()),
                                                  *room_names(item), item['room'] + item['name']]
            }]
            if not matches:
                return None
        if len(matches) != 1:
            self._save_clarification(owner, original, intent, options, source)
            return self.clarify('needs_clarification', '请按列表序号选择一台设备。')
        selected, = matches
        current = next((item for item in self.inventory.list_devices() if item['entity_id'] == selected['entity_id']), None)
        fields = ('name', 'room', 'access', 'kind', 'supported_services', 'available')
        if current is None or any(current.get(field) != selected.get(field) for field in fields):
            return self.clarify('needs_clarification', '设备目录已变化，请重述原指令。')
        # Only a single ambiguous selector can be narrowed by an ordinal reply.
        if len(intent.get('steps', [])) != 1:
            return self.clarify('needs_clarification', '请分别指定每个动作的设备。')
        step, = intent['steps']
        ref = 'clarification-selection'
        selected_intent = {**intent, 'steps': [{**step, 'select': {**step['select'], 'ref': ref}}]}
        return self.resolve_household_intent(original, owner, selected_intent, source=source,
                                             references={ref: selected['entity_id']})

    def _continue_recent_adjustment(self, text, owner):
        value = self.normalized(text)
        adjustments = {
            '再亮一点': 10, '再亮一些': 10, '亮一点': 10, '亮一些': 10,
            '调亮一点': 10, '调亮一些': 10, '再调高一点': 10, '再调亮一点': 10,
            '再暗一点': -10, '再暗一些': -10, '暗一点': -10, '暗一些': -10,
            '调暗一点': -10, '调暗一些': -10, '再调低一点': -10, '再调暗一点': -10,
        }
        amount = adjustments.get(value)
        kind = 'light'
        if amount is None:
            temperature = re.fullmatch(r'(?:再)?(?:调高|调低)([0-9零一二两三四五六七八九十百]+)度', value)
            if temperature is None:
                return None
            try:
                amount = spoken_integer(temperature[1])
            except ValueError:
                return self.clarify('needs_clarification', '请给出明确的温度变化。')
            if not 1 <= amount <= 100:
                return self.clarify('needs_clarification', '请给出明确的温度变化。')
            if value.startswith('调低') or value.startswith('再调低'):
                amount = -amount
            kind = 'climate'
        with self.context_lock:
            previous = self.recent_targets.get(owner)
        if previous is None or previous[0] <= time.monotonic():
            return None
        targets = previous[1]
        if len(targets) != 1 or targets[0]['kind'] != kind:
            label = '灯' if kind == 'light' else '空调'
            return self.clarify('needs_clarification', f'请指出要调节的{label}。')
        target, = targets
        prior_action = next((action for action in previous[2] if action['entity_id'] == target['entity_id']), None)
        reference = 'recent-target'
        operation = 'adjust'
        value_data = {'unit': 'percent' if kind == 'light' else 'celsius', 'magnitude': amount}
        if kind == 'light' and prior_action is not None:
            brightness = prior_action.get('data', {}).get('brightness_pct')
            if type(brightness) is int:
                operation = 'set'
                value_data['magnitude'] = min(100, max(1, brightness + amount))
        elif kind == 'climate' and prior_action is not None:
            temperature = prior_action.get('data', {}).get('temperature')
            if type(temperature) in (int, float):
                operation = 'set'
                value_data['magnitude'] = temperature + amount
        intent = {'kind': 'control', 'steps': [{
            'select': {'ref': reference}, 'operation': operation, 'value': value_data,
        }]}
        return self.resolve_household_intent(
            text, owner, intent, source='local-intent', references={reference: target['entity_id']},
        )

    def operator_proposal(self, text, owner, *, local_only=False):
        card = self._operator_proposal(text, owner, local_only=local_only)
        ids = {action['entity_id'] for action in card.get('actions', ())}
        devices = tuple(device for device in self.inventory.list_devices() if device['entity_id'] in ids) if ids else ()
        with self.context_lock:
            self.recent_targets.pop(owner, None)
            if card['status'] == 'awaiting_confirmation' and not card.get('schedule_id') and 1 <= len(devices) <= 8:
                now = time.monotonic()
                self.recent_targets = {key: value for key, value in self.recent_targets.items() if value[0] > now}
                if len(self.recent_targets) < 128:
                    self.recent_targets[owner] = (now + 120, devices, tuple(card.get('actions', ())))
        return card

    def _operator_proposal(self, text, owner, *, local_only=False):
        started = time.perf_counter()
        if not isinstance(text, str) or not 0 < len(text.strip()) <= 2000:
            raise ValueError('请输入 1 到 2000 个字符。')
        privacy = request_privacy_mode(text)
        if privacy != 'standard':
            if privacy == 'no_upload':
                local_text = self._strip_no_upload_prefix(text)
                raw = self.controller.propose_local_no_upload(text, local_text)
                card = self.card(raw, raw['metadata']['route']['backend'])
                if card['status'] == 'awaiting_confirmation':
                    self.bind('proposal', card['proposal_id'], owner)
            else:
                card = self.propose({'text': text}, owner=owner)
            card['rule_refs'] = ['RULE-006']
            card['trace'] = self._local_trace(
                text, privacy, card.get('source', 'local-rules'), 'privacy-bypass',
                'verified_local_privacy' if card['status'] == 'awaiting_confirmation' else 'blocked_offline',
                rule_refs=['RULE-006'], started=started,
            )
            return card
        follow_up = self._continue_clarification(text, owner)
        if follow_up is not None:
            return follow_up
        relative_follow_up = self._continue_recent_adjustment(text, owner)
        if relative_follow_up is not None:
            return relative_follow_up
        value = self.normalized(text)
        if value in ('关掉它', '关闭它', '把它关了', '把它关掉'):
            with self.context_lock:
                previous = self.recent_targets.get(owner)
            if previous and previous[0] > time.monotonic():
                options = previous[1]
                intent = {'kind': 'control', 'steps': [{'select': {'quantity': 'one'}, 'operation': 'off'}]}
                self._save_clarification(owner, text, intent, options, 'local-intent')
                if len(options) == 1:
                    return self._continue_clarification('第一个', owner)
                return {**self.clarify('needs_clarification', '要关闭哪一台？请回复名称、房间或序号。'),
                        'options': [{'name': item['name'], 'room': item['room']} for item in options]}
            return self.clarify('needs_clarification', '请指定要关闭的设备。')
        try:
            local_intent = parse_local_intent(text)
        except IntentError as exc:
            return self.clarify('needs_clarification', str(exc))
        if local_intent is not None and local_intent['kind'] == 'automation':
            return self.resolve_household_intent(text, owner, local_intent, source='local-intent')
        if local_intent is None and explicit_automation(text):
            return self.clarify('needs_clarification', '请明确一次性时间和动作，或重述可立即核对的状态条件。')
        if self.workflow is not None and not local_only:
            cloud_trace = None

            def with_origin(card, origin):
                card = {**card, 'planning_origin': origin}
                runtime = cloud_provenance(cloud_trace)
                if runtime:
                    trace = card.get('trace')
                    if trace is None:
                        trace = self._local_trace(text, privacy, 'agentarts', 'agentarts-workflow',
                                                  card.get('status'), started=started)
                        trace['timing_ms']['cloud_ms'] = cloud_trace.get('elapsed_ms', 0.0)
                    card['trace'] = {**trace, 'agentarts_session_id': cloud_trace.get('session_id'),
                                     'agentarts_session_origin': 'sensehome_client', 'agentarts_runtime': runtime}
                return card

            try:
                with self.workflow_context(owner, text) as context:
                    household = getattr(self.workflow, 'mode', 'gateway') == 'household'
                    references = None
                    if household:
                        devices = [device for device in self.inventory.list_devices() if any(
                            self.normalized(label) in value for label in (
                                device['room'], *device.get('room_aliases', ()),
                                device['name'], *device.get('aliases', ()),
                            ) if label)]
                        home_context, references = build_household_context(devices)
                        response = self.workflow(text, '', home_context=home_context)
                    else:
                        response = self.workflow(text, context)
                    cloud_trace = getattr(self.workflow, 'last_trace', None)
                    if local_intent is not None and (local_intent['kind'] == 'query' or 'condition' in local_intent):
                        # The user-specified state predicate and scope are evaluated locally for all cloud formats.
                        card = self.resolve_household_intent(text, owner, local_intent, source='agentarts',
                                                             cloud_trace=cloud_trace)
                        return with_origin(card, 'local_intent')
                    read_intent = self._explicit_read_intent(value)
                    if read_intent is not None:
                        card = self.resolve_household_intent(
                            text, owner, read_intent, source='agentarts', cloud_trace=cloud_trace,
                        )
                        return with_origin(card, 'local_intent')
                    cloud_intent = response.get('intent') if 'intent' in response else response
                    if isinstance(cloud_intent, dict) and 'schema_version' in cloud_intent:
                        card = self.resolve_household_intent(
                            text, owner, cloud_intent, source='agentarts', cloud_trace=cloud_trace, references=references,
                            untrusted=True,
                        )
                        return with_origin(card, 'agentarts_intent')
                    if household:
                        card = self.clarify('invalid_candidate', '家庭工作流必须返回版本化意图。', 'agentarts')
                        return with_origin(card, 'none')
                    if response.get('status') == 'awaiting_confirmation':
                        card = {**self.owned_proposal(response['proposal_id'], owner, context=context), 'source': 'agentarts'}
                        if isinstance(cloud_trace, dict) and cloud_trace.get('session_id') and 'trace' not in card:
                            card['trace'] = {
                                'agentarts_session_id': cloud_trace['session_id'],
                                'agentarts_session_origin': 'sensehome_client',
                                'agentarts_runtime': cloud_provenance(cloud_trace),
                                'agent_role': 'agentarts-workflow',
                                'privacy_policy': privacy,
                                'guard_status': 'verified_for_confirmation',
                                'timing_ms': {'cloud_ms': cloud_trace.get('elapsed_ms', 0.0), 'guard_ms': 0.0,
                                              'total_ms': cloud_trace.get('elapsed_ms', 0.0)},
                                'steps': [
                                    {'stage': 'privacy_gate', 'label': '边缘隐私分级', 'status': 'passed', 'detail': '标准请求'},
                                    {'stage': 'router', 'label': 'AgentArts 云端工作流', 'status': 'completed',
                                     'detail': f'Session {cloud_trace["session_id"][:12]}'},
                                    {'stage': 'edge_guardrail', 'label': '边缘护栏建卡', 'status': 'verified_for_confirmation',
                                     'detail': '已绑定原句与会话，等待人工确认'},
                                ],
                            }
                        return with_origin(card, 'gateway_local_tool')
                    if response.get('result_kind') in ('proposal', 'clarification', 'read_only_report'):
                        if self._is_structured_candidate(response):
                            expected = self._ground_cloud_checklist(text, response)
                            card = evaluate_cloud_candidate(
                                text, response, self.controller, self.inventory,
                                source='agentarts', cloud_trace=cloud_trace, expected_dependencies=expected,
                            )
                            if card.get('status') == 'awaiting_confirmation':
                                self.bind('proposal', card['proposal_id'], owner)
                            return with_origin(card, 'agentarts_gateway')
                        card = self.propose({'text': text, 'candidate': response}, owner=owner)
                        return with_origin(card, 'local_intent' if card.get('source') == 'local-scene'
                                           else 'agentarts_gateway')
                    if response.get('status') == 'clarification':
                        card = self.clarify(response.get('code') or 'needs_clarification',
                                            str(response.get('reason') or '请明确房间和设备。'), 'agentarts')
                        return with_origin(card, 'agentarts_gateway')
                    raise ValueError('unexpected AgentArts workflow output')
            except IntentError as exc:
                return with_origin(self.clarify('guardrail_semantic_mismatch', str(exc), 'local-guardrail'),
                                   'local_intent')
            except (OSError, ValueError, KeyError, PermissionError, TypeError) as exc:
                cloud_trace = getattr(self.workflow, 'last_trace', None) or {}
                LOG.warning(
                    'AgentArts workflow failed: session=%s error=%s http_status=%s format=%s',
                    cloud_trace.get('session_id', '-'),
                    type(exc).__name__,
                    cloud_trace.get('http_status', '-'),
                    cloud_trace.get('response_format', '-'),
                )
                return {**self.clarify('model_unavailable', 'AgentArts 暂不可用，可以在本地重试。', 'agentarts'),
                        'local_retry_available': True}
        if local_intent is not None:
            # Preserve the existing single-device lookup API for an exact,
            # unambiguous inventory match. Compound reports retain their scope.
            direct = re.fullmatch(r'(?:帮我)?(?:查看|查询)([^,，、和及与跟]+)', value)
            if direct and local_intent['kind'] == 'query' and len(local_intent['steps']) == 1:
                matches = self.device_candidates(direct[1])
                if len(matches) == 1:
                    return self._device_state_card(matches[0], text, privacy, started)
            return self.resolve_household_intent(text, owner, local_intent, source='local-intent')
        local_candidate = plan_local_checklist(
            text, self.controller, self.inventory, self.care, sensing_provider=self.sensing_report)
        if local_candidate is not None:
            card = evaluate_cloud_candidate(
                text, local_candidate, self.controller, self.inventory,
                source='local-copilot', cloud_trace=None,
            )
            if card.get('status') == 'awaiting_confirmation':
                self.bind('proposal', card['proposal_id'], owner)
            if local_candidate.get('care_advisory'):
                card['care_advisory'] = local_candidate['care_advisory']
            return card
        if re.search(r'和|与|及|、', value):
            try:
                read_intent = self._explicit_read_intent(value)
            except IntentError as exc:
                return self.clarify('needs_clarification', str(exc))
            if read_intent is not None:
                return self.resolve_household_intent(text, owner, read_intent, source='local-intent')
        read = re.fullmatch(
            r'(?:请问|看看|查看|查询)?(.+?)(?:现在|目前)?'
            r'(?:什么状态|(?:设定|设在|设置为)多少度|(?:开度|开了|开)多少)', value,
        ) or re.fullmatch(r'(?:帮我)?(?:看看|查看|查询)(.+?)(?:的状态)?', value)
        if read:
            matches = self.device_candidates(read.group(1))
            if len(matches) != 1:
                return self.clarify('device_not_found' if not matches else 'needs_clarification', '请指定要查看的设备。')
            return self._device_state_card(matches[0], text, privacy, started)
        if self.intent_model is not None and not local_only:
            if self.intent_model_source == 'local_model':
                card = self.propose({'text': text}, owner=owner)
                if card['status'] == 'awaiting_confirmation':
                    return card
            return self._model_proposal(text, owner)
        card = self.propose({'text': text}, owner=owner)
        if 'trace' not in card:
            refs = ['RULE-004'] if value in STUDY_SCENE or value in ('我想看书', '我想阅读', '我要看书') else []
            if refs:
                card['rule_refs'] = refs
            card['trace'] = self._local_trace(
                text, privacy, card.get('source', 'local-rules'),
                'scene-agent' if value in STUDY_SCENE else 'local-rules',
                'verified_for_confirmation' if card['status'] == 'awaiting_confirmation' else 'needs_clarification',
                rule_refs=refs, started=started,
            )
        return card

    def _model_proposal(self, text, owner):
        source = self.intent_model_source
        label = 'DeepSeek' if source == 'deepseek' else '本机模型'
        try:
            intent, runtime = self.intent_model(text)
        except DeepSeekError as exc:
            code = 'invalid_candidate' if exc.code == 'invalid_response' else 'model_unavailable'
            reason = (f'{label}返回的意图格式无效，可用规则重试。' if code == 'invalid_candidate'
                      else f'{label}暂不可用，可用规则重试。')
            LOG.warning('%s planning failed: %s HTTP %s', source, exc.code, exc.http_status or '-')
            return {**self.clarify(code, reason, source),
                    f'{source}_attempted': True, f'{source}_error': exc.code,
                    f'{source}_http_status': exc.http_status, 'local_retry_available': True}
        origin = f'{source}_intent'
        if intent['kind'] == 'clarify':
            local = self.propose({'text': text}, owner=owner)
            if local['status'] == 'awaiting_confirmation':
                return {**local, 'planning_origin': 'local_after_model_clarification',
                        f'{source}_attempted': True, f'{source}_runtime': runtime}
        if set(intent) & {'trigger', 'condition', 'exclude'}:
            card = self.clarify('needs_clarification', '请明确即时动作，或使用可在本地核对的条件、排除和定时。', source)
        else:
            card = self.resolve_household_intent(text, owner, intent, source=source, untrusted=True,
                                                 cloud_trace={'elapsed_ms': runtime['elapsed_ms']})
        if card['status'] == 'clarification':
            card['local_retry_available'] = True
        return {**card, 'planning_origin': origin,
                f'{source}_attempted': True, f'{source}_runtime': runtime}

    def propose(self, body, *, owner):
        if set(body) - {'text', 'candidate'}:
            raise ValueError('unsupported proposal fields')
        text = body.get('text')
        if not isinstance(text, str) or not 0 < len(text.strip()) <= 2000:
            raise ValueError('请输入 1 到 2000 个字符。')
        candidate = body.get('candidate')
        privacy = request_privacy_mode(text)
        value = self.normalized(text)
        if privacy == 'standard' and value in STUDY_SCENE:
            result = self.controller.propose('把书房的阅读灯调到40%，拉开书房窗帘')
            source = 'local-scene'
        else:
            result = self.controller.propose_candidate(text, candidate) if candidate is not None and privacy == 'standard' else self.controller.propose(text)
            source = result['metadata']['route']['backend']
        card = self.card(result, source)
        if card['status'] == 'awaiting_confirmation':
            self.bind('proposal', card['proposal_id'], owner)
        elif privacy == 'standard':
            card['code'] = 'needs_clarification'
            if value in ('我想看书', '我想阅读', '我要看书'):
                card['reason'] = '你在哪个房间阅读？请在指令里带上房间。'
            match = re.fullmatch(r'(?:打开|关闭)([^，,]+)', value)
            if match:
                devices = self.device_candidates(match.group(1))
                if not devices:
                    card.update(code='device_not_found', reason='目录中没有唯一匹配的设备，请核对设备名称或房间。')
                elif len(devices) == 1 and devices[0]['access'] != 'control':
                    card.update(code='unsupported_action', reason='该设备目前仅支持查询。')
                elif len(devices) == 1 and (not devices[0]['available'] or
                        self.inventory.get_device_state(devices[0]['entity_id'])['state'] in ('unavailable', 'unknown')):
                    card.update(code='device_offline', reason='设备当前离线或状态不可读。')
        return card

    def _explicit_read_intent(self, normalized):
        match = re.fullmatch(r'(?:请|帮我)?(?:看看|告诉我|(?:只|仅)?(?:查看|查询)|(?:只|仅)查)'
                             r'([^，,；;]+?)(?:的状态)?', normalized)
        if match is None:
            return None
        selectors = []
        for name in re.split(r'和|与|及|、', match[1]):
            candidates = self.device_candidates(name)
            if not candidates and name in ('门磁', '温度', '湿度'):
                candidates = [device for device in self.inventory.list_devices()
                              if device['kind'] in ('sensor', 'binary_sensor') and name in device['name']]
            if len(candidates) != 1:
                raise IntentError('请明确每一项要查询的房间与设备。')
            device, = candidates
            selectors.append({'select': {'area': device['room'], 'name': device['name']}, 'operation': 'read'})
        return {'kind': 'query', 'steps': selectors}

    def _ground_household_control(self, text, candidate, expected):
        local = plan_local_checklist(text, self.controller, self.inventory, self.care)
        if local is None or local.get('agent_role') != 'leave-home-agent':
            validate_control_grounding(text, candidate['actions'], self.controller, expected)
            return candidate
        if local['result_kind'] != candidate['result_kind'] or local['actions'] != candidate['actions']:
            raise IntentError('云端候选与原指令的本地检查单不一致，请重新生成。')

        states = {action['entity_id']: 'on' for action in local['actions']}
        states.update({item['entity_id']: 'off' for item in local['checklist']['skipped']})
        missing = states.keys() - expected.keys()
        if missing:
            expected.update(self.controller.snapshot(missing))
        if any(eid not in expected or expected[eid].get('state') != state or expected[eid].get('read_error_type')
               for eid, state in states.items()):
            raise IntentError('识别离家检查范围时设备状态已变化，请重新生成。')
        return local

    def _ground_cloud_checklist(self, text, candidate):
        actions = candidate.get('actions')
        if not isinstance(actions, list) or not actions or candidate.get('result_kind') != 'proposal':
            return None
        if any(not isinstance(action, dict) or not isinstance(action.get('entity_id'), str) for action in actions):
            raise IntentError('云端候选包含无效的设备动作。')
        catalog_ids = {item['entity_id'] for item in self.controller.catalog}
        if any(action['entity_id'] not in catalog_ids for action in actions):
            raise IntentError('云端候选包含未登记设备。')
        local = plan_local_checklist(text, self.controller, self.inventory, self.care)
        watched = {action['entity_id'] for action in actions}
        if local is not None:
            local_actions = local.get('actions', [])
            if actions != local_actions:
                raise IntentError('云端候选与原指令的本地检查单不一致，请重新生成。')
            watched.update(item['entity_id'] for item in local.get('checklist', {}).get('skipped', ()))
        checklist = candidate.get('checklist')
        if isinstance(checklist, dict) and isinstance(checklist.get('skipped'), list):
            watched.update(item['entity_id'] for item in checklist['skipped']
                           if isinstance(item, dict) and isinstance(item.get('entity_id'), str)
                           and item['entity_id'] in catalog_ids)
        states = self.controller.snapshot(watched)
        if local is None:
            validate_control_grounding(text, actions, self.controller, states)
        return states

    def tool_proposal(self, body):
        context = self.get_context(body.get('context'))
        provided_text = body.get('text')
        if context is None:
            if body.get('context'):
                raise PermissionError('workflow context expired')
            # Console test runs have no operator session. Their cards cannot be executed from the UI.
            owner, text = 'tool', provided_text
        else:
            owner, text = context
            if text != provided_text:
                raise PermissionError('workflow changed the original request')
        data = {key: value for key, value in body.items() if key != 'context'}
        candidate = data.get('candidate')
        if candidate is not None and self._is_structured_candidate(candidate):
            try:
                expected = self._ground_cloud_checklist(text, candidate)
            except IntentError as exc:
                return self.clarify('guardrail_semantic_mismatch', str(exc), 'local-guardrail')
            card = evaluate_cloud_candidate(text, candidate, self.controller, self.inventory, source='agentarts',
                                            expected_dependencies=expected)
            if card.get('status') == 'awaiting_confirmation':
                self.bind('proposal', card['proposal_id'], owner)
        else:
            card = self.propose(data, owner=owner)
        if context is not None and card['status'] == 'awaiting_confirmation':
            self.bind('workflow_proposal', card['proposal_id'], body['context'])
        return card

    def sensing_report(self, *, verify_position=False, runtime_rollback=False):
        return sensing_report(replay=self.csi_csv, replay_area=self.csi_room, observations=self.csi_observations,
                              versions=self.csi_versions,
                              position_verifier=self.csi_position_verifier if verify_position else None,
                              runtime_rollback=runtime_rollback,
                              demo=self.controller.mode == 'software-demo')

    def advise_care_incident(self, incident_id):
        incident = self.care.get_incident(incident_id)
        if incident is None:
            raise KeyError(incident_id)
        if incident['type'] != 'sos':
            raise ValueError('SOS advice is unavailable for simulated emergency scenarios')
        base_advisory = build_care_advisory(incident, self.inventory, self.sensing_report(),
                                           source='local-care-copilot')
        if self.workflow is not None and getattr(self.workflow, 'mode', 'gateway') == 'gateway':
            prompt = (f'请针对照护SOS事件 {incident_id}（房间：{incident["area_id"]}，状态：{incident["status"]}）'
                      '结合居家照护SOP预案生成家属研判与处置建议')
            try:
                with self.workflow_context('care-copilot', prompt) as context:
                    cloud_resp = self.workflow(prompt, context)
                if isinstance(cloud_resp, dict) and isinstance(cloud_resp.get('reason'), str) and cloud_resp['reason'].strip():
                    base_advisory['cloud_summary'] = cloud_resp['reason'].strip()
                    base_advisory['source'] = 'agentarts'
            except (OSError, ValueError, KeyError, PermissionError, TypeError):
                pass
        return base_advisory

    def apply_demo_preset(self, body):
        if self.controller.mode != 'software-demo':
            raise PermissionError('demo presets are available only in software-demo mode')
        preset = body.get('preset')
        client = self.controller.client
        catalog_map = {e['entity_id']: e for e in self.controller.catalog}
        if preset == 'leave_home_ready':
            desired = {
                'light.reading': ('light.turn_on', {'brightness_pct': 80}),
                'light.living': ('light.turn_on', {}),
                'light.patio': ('light.turn_off', {}),
                'light.bedroom': ('light.turn_off', {}),
                'light.kitchen': ('light.turn_off', {}),
                'light.bathroom': ('light.turn_off', {}),
                'light.entry': ('light.turn_off', {}),
            }
            for eid, (service, data) in desired.items():
                if eid in catalog_map:
                    client.call_service(eid, service, data)
            if 'binary_sensor.front_door' in self.inventory.extra_states:
                self.inventory.set_extra_state('binary_sensor.front_door', 'on', str(time.time_ns()))
            return {'preset': preset, 'summary': '已准备离家演示初始态：书房灯亮、客厅灯亮、阳台灯灭、入户门磁打开。'}
        if preset == 'leave_home_all_off':
            for eid in ('light.reading', 'light.patio', 'light.bedroom', 'light.kitchen', 'light.bathroom', 'light.entry'):
                if eid in catalog_map:
                    client.call_service(eid, 'light.turn_off', {})
            if 'light.living' in catalog_map:
                client.call_service('light.living', 'light.turn_on', {})
            if 'binary_sensor.front_door' in self.inventory.extra_states:
                self.inventory.set_extra_state('binary_sensor.front_door', 'off', str(time.time_ns()))
            return {'preset': preset, 'summary': '已切换为全灭态：仅客厅灯亮、其余灯均已关闭、入户门磁已关闭。'}
        if preset == 'inject_state_drift':
            target = body.get('entity_id') or 'light.patio'
            if not isinstance(target, str) or target not in catalog_map or catalog_map[target]['kind'] != 'light':
                raise ValueError('state drift target must be a known catalog light')
            current = self.inventory.get_device_state(target)['state']
            service = 'light.turn_off' if current == 'on' else 'light.turn_on'
            client.call_service(target, service, {})
            new_state = self.inventory.get_device_state(target)['state']
            return {
                'preset': preset,
                'entity_id': target,
                'previous_state': current,
                'new_state': new_state,
                'summary': f'已注入确认前状态漂移：{target} 由 {current} 变为 {new_state}。此时点击“确认执行”将被边缘护栏拦截。',
            }
        if preset == 'toggle_device':
            eid = body.get('entity_id')
            if not isinstance(eid, str) or not eid:
                raise ValueError('entity_id is required')
            if eid == 'binary_sensor.front_door' and eid in self.inventory.extra_states:
                current = self.inventory.get_device_state(eid)['state']
                updated = self.inventory.set_extra_state(eid, 'off' if current == 'on' else 'on', str(time.time_ns()))
                return {'preset': preset, 'entity_id': eid, 'new_state': updated['state']}
            if eid not in catalog_map:
                raise ValueError('unknown controllable entity_id')
            current = self.inventory.get_device_state(eid)['state']
            if eid.startswith('light.'):
                client.call_service(eid, 'light.turn_off' if current == 'on' else 'light.turn_on', {})
            elif eid.startswith('switch.'):
                client.call_service(eid, 'switch.turn_off' if current == 'on' else 'switch.turn_on', {})
            elif eid.startswith('cover.'):
                client.call_service(eid, 'cover.close_cover' if current == 'open' else 'cover.open_cover', {})
            else:
                raise ValueError('unsupported toggle entity')
            return {'preset': preset, 'entity_id': eid, 'new_state': self.inventory.get_device_state(eid)['state']}
        raise ValueError('unknown demo preset')

    def confirm(self, body, *, owner):
        if owner == 'tool' or not isinstance(body.get('proposal_id'), str) or not self.owns('proposal', body['proposal_id'], owner):
            raise PermissionError('proposal belongs to another session')
        request_id = body.get('request_id')
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 128:
            raise ValueError('invalid request ID')
        if set(body) != {'proposal_id', 'digest', 'request_id', 'confirmed'} or body['confirmed'] is not True:
            raise ValueError('explicit confirmation required')
        self.bind('receipt', request_id, owner)
        return self._with_cover_feedback(self.controller.confirm(body))

    def _with_cover_feedback(self, receipt):
        if self.csi_position_verifier is None or not any(step.get('platform_context_id') for step in receipt['steps']):
            return receipt
        request_id = receipt['request_id']
        with self.db() as db:
            cached = dict(db.execute('SELECT ordinal,evidence FROM web_csi_receipts WHERE request_id=?', (request_id,)))
        covers = [row for row in self.inventory.list_devices() if row['kind'] == 'cover']
        report = None
        steps = []
        for step in receipt['steps']:
            if step['ordinal'] in cached:
                step = {**step, 'csi_feedback': json.loads(cached[step['ordinal']])}
            elif step.get('platform_context_id'):
                areas = {row['room'] for row in covers if row['entity_id'] == step['entity_id']}
                if len(areas) == 1 and sum(row['room'] in areas for row in covers) == 1:
                    if report is None:
                        report = self.sensing_report(verify_position=True)
                    evidence = cover_receipt_feedback(step, report, areas.pop())
                    if evidence is not None:
                        with self.db() as db:
                            db.execute('INSERT OR IGNORE INTO web_csi_receipts VALUES (?,?,?)',
                                       (request_id, step['ordinal'], canonical(evidence)))
                            saved, = db.execute('SELECT evidence FROM web_csi_receipts WHERE request_id=? AND ordinal=?',
                                                (request_id, step['ordinal'])).fetchone()
                        step = {**step, 'csi_feedback': json.loads(saved)}
            steps.append(step)
        return {**receipt, 'steps': steps}

    def _auto_light_replay(self, request_id, row, owner, fingerprint):
        if row != (owner, fingerprint):
            raise ValueError('该指令编号已用于另一条请求。')
        receipt = self.controller.receipt(request_id)
        if receipt is None:
            return {'status': 'unknown', 'request_id': request_id, 'duplicate': True,
                    'reason': '原请求仍在处理或已中断。请查看设备状态后再发新指令。'}
        return {**receipt, 'auto_authorized': True, 'duplicate': True}

    def _operator_command(self, body, owner):
        text = body['text']
        local_only = body.get('local_only', False)
        nonce = body.get('request_id')
        if 'request_id' in body and (not isinstance(nonce, str) or not SESSION.fullmatch(nonce)):
            raise ValueError('invalid command request ID')
        if not isinstance(text, str) or not 0 < len(text.strip()) <= 2000:
            raise ValueError('请输入 1 到 2000 个字符。')
        request_id = 'auto-light-' + sha256(canonical([owner, nonce]).encode()).hexdigest()
        fingerprint = sha256(canonical([text, local_only]).encode()).hexdigest()
        lookup = 'SELECT owner, fingerprint FROM web_auto_lights WHERE id=?'
        if nonce is not None:
            with self.db() as db:
                row = db.execute(lookup, (request_id,)).fetchone()
            if row is not None:
                return self._auto_light_replay(request_id, row, owner, fingerprint)
        catalog = self.controller.catalog
        reply = self.operator_proposal(text, owner, local_only=local_only)
        if reply.get('status') in ('awaiting_confirmation', 'batch_review') and self.controller.catalog is not catalog:
            if reply.get('schedule_id'):
                self.scheduler.cancel(reply['schedule_id'])
            return self.clarify('catalog_changed', '设备目录刚刚更新，请重新生成操作。')
        if nonce is None or not self._light_auto_allowed(text, reply, catalog):
            return reply
        with self.db() as db:
            inserted = db.execute('INSERT OR IGNORE INTO web_auto_lights VALUES (?,?,?)',
                                  (request_id, owner, fingerprint)).rowcount
            row = db.execute(lookup, (request_id,)).fetchone()
        if not inserted:
            return self._auto_light_replay(request_id, row, owner, fingerprint)
        receipt = self.confirm({'proposal_id': reply['proposal_id'], 'digest': reply['digest'],
                                'request_id': request_id, 'confirmed': True}, owner=owner)
        return {**receipt, 'trace': reply.get('trace'), 'auto_authorized': True}

    def _light_auto_allowed(self, text, card, catalog):
        path = self.directory / 'auto_lights.json'
        actions = card.get('actions', ())
        if (not path.is_file() or len(actions) != 1 or card.get('status') != 'awaiting_confirmation'
                or not card.get('proposal_id') or card.get('schedule_id') or card.get('batch_id')):
            return False
        action, = actions
        service, entity, data = (action[key] for key in ('service', 'entity_id', 'data'))
        operation = {('light.turn_off', ()): 'off', ('light.turn_on', ()): 'on',
                     ('light.turn_on', ('brightness_pct',)): 'brightness'}.get((service, tuple(data)))
        try:
            policy = load(path)
        except (OSError, ValueError):
            LOG.warning('Invalid auto_lights.json, using manual confirmation')
            return False
        grants = policy.get(entity) if isinstance(policy, dict) else None
        if operation is None or not isinstance(grants, list) or operation not in grants:
            return False
        # Independent interpretation is required before bypassing the confirmation UI.
        # The controller still checks the original proposal's snapshot at dispatch.
        result = catalog_rules({'request': text, 'catalog': catalog, 'states': self.controller.snapshot([entity])})
        return result.get('actions') == actions

    def dispatch(self, method, path, query, body, role, owner):
        if method == 'POST' and path == '/mcp':
            if role != 'tool':
                raise PermissionError('tool credential required for MCP endpoint')
            return self.mcp.handle_jsonrpc(body)
        if method == 'GET' and path == '/api/v1/mcp/manifest':
            return self.mcp.manifest()
        if method == 'GET' and path == '/api/v1/rules':
            return get_rules_catalog(query=query.get('q', [None])[0], category=query.get('category', [None])[0])
        if method == 'GET' and path == '/api/v1/devices':
            items = self.inventory.list_devices(query.get('room', [None])[0])
            payload = dict(devices=items, mode=self.controller.mode,
                           workflow='agentarts' if self.workflow else self.intent_model_source if self.intent_model else 'local',
                           workflow_mode=getattr(self.workflow, 'mode', 'gateway') if self.workflow
                           else 'household' if self.intent_model else 'local',
                           mcp_tools=len(self.mcp.manifest()['tools']), guardrail='edge-firewall-active')
            if role == 'operator' and self.joint_reader is not None:
                payload['joint_reader'] = True
            if query.get('include_states', ['0'])[0] == '1':
                payload['states'] = {item['entity_id']: self.inventory.get_device_state(item['entity_id']) for item in items}
            return payload
        state = re.fullmatch(r'/api/v1/devices/([^/]+)/state', path)
        if method == 'GET' and state:
            return self.inventory.get_device_state(state.group(1))
        if method == 'POST' and path == '/api/v1/proposals':
            if role == 'tool':
                return self.tool_proposal(body)
            if ('text' not in body or set(body) - {'text', 'local_only', 'request_id'}
                    or type(body.get('local_only', False)) is not bool):
                raise ValueError('operator proposal requires text and allows local_only and request_id')
            return self._operator_command(body, owner)
        incident = re.fullmatch(r'/api/v1/care/incidents/([A-Za-z0-9_-]+)', path)
        if method == 'GET' and incident:
            result = self.care.get_incident(incident.group(1))
            if result is None:
                raise KeyError(path)
            return result
        if role != 'operator':
            raise PermissionError('operator permission required')
        if method == 'POST' and path == '/api/v1/demo/preset':
            return self.apply_demo_preset(body)
        if method == 'POST' and path == '/api/v1/inspection-care':
            if role != 'operator' or self.joint_reader is None:
                raise PermissionError('joint reader not enabled')
            if body != {'scenario': 'inspection-care-read-only'}:
                raise ValueError('fixed read-only scenario required')
            try:
                report = self.joint_reader.parallel_inspection_care()
                return dict(snapshot=validated_snapshot(report), read_id=report['read_id'],
                            actions=[], elapsed_ms={k: t['elapsed_ms']
                                                   for k,t in self.joint_reader.last_trace.items()})
            except Exception:
                raise ValueError('联合查询未完成或数据不一致，未返回部分结果。') from None
        if method == 'POST' and path == '/api/v1/confirm':
            return self.confirm(body, owner=owner)
        batch = re.fullmatch(r'/api/v1/batches/([0-9a-f]{32})/(\d{1,2})(/confirm)?', path)
        if method == 'POST' and batch:
            index = int(batch[2])
            if batch[3]:
                return self.confirm_batch(batch[1], index, body, owner)
            if body:
                raise ValueError('batch selection does not accept action overrides')
            return self.open_batch(batch[1], index, owner)
        receipt = re.fullmatch(r'/api/v1/receipts/([^/]+)', path)
        if method == 'GET' and receipt:
            request_id = receipt.group(1)
            if not self.owns('receipt', request_id, owner):
                raise KeyError(path)
            result = self.controller.receipt(request_id)
            if result is None:
                raise KeyError(path)
            return self._with_cover_feedback(result)
        if method == 'GET' and path == '/api/v1/schedules':
            return dict(schedules=[task for task in self.scheduler.list_schedules()
                                   if self.owns('schedule', task['schedule_id'], owner)])
        schedule = re.fullmatch(r'/api/v1/schedules/([a-z0-9]+)/(?P<action>confirm|cancel)', path)
        if method == 'POST' and schedule:
            key = schedule.group(1)
            if not self.owns('schedule', key, owner):
                raise KeyError(path)
            if schedule['action'] == 'confirm':
                if set(body) != {'digest'}:
                    raise ValueError('schedule digest is required')
                return self.scheduler.confirm(key, body['digest'])
            return self.scheduler.cancel(key)
        if method == 'GET' and path == '/api/v1/care/incidents':
            return dict(incidents=self.care.list_incidents(),
                        care_monitor=self.care_monitor.health() if self.care_monitor else [])
        if method == 'POST' and path == '/api/v1/care/replay':
            if role != 'operator':
                raise PermissionError('operator required')
            if set(body) != {'event_id', 'area_id', 'report'}:
                raise ValueError('expected a simulated sensor report')
            report = body['report']
            if not isinstance(report, dict):
                raise ValueError('invalid report')
            if report.get('serviceId') == 'smokeDetector':
                data = report.get('data')
                if not isinstance(data, dict) or type(data.get('alarm')) is not int or data['alarm'] not in (0, 1):
                    raise ValueError('expected a binary simulated smoke alarm')
                scenario = 'fire' if data['alarm'] else None
            elif report.get('serviceId') == 'transcript' and isinstance(report.get('text'), str):
                scenario = 'voice_help' if voice_help_requested(report['text']) else None
            else:
                raise ValueError('unknown simulated input')
            if not scenario:
                return dict(triggered=False, actions=[], external_sent=False)
            return self.care.create_event(body['event_id'], area_id=body['area_id'], scenario=scenario)
        if method == 'POST' and path == '/api/v1/care/events':
            if set(body) - {'event_id', 'area_id', 'scenario'} or 'event_id' not in body:
                raise ValueError('provide an event ID and optional area')
            return self.care.create_event(body['event_id'], area_id=body.get('area_id', 'bedroom'),
                                          scenario=body.get('scenario', 'sos'))
        advise = re.fullmatch(r'/api/v1/care/incidents/([A-Za-z0-9_-]+)/advise', path)
        if method == 'POST' and advise:
            return self.advise_care_incident(advise.group(1))
        acknowledgment = re.fullmatch(r'/api/v1/care/incidents/([A-Za-z0-9_-]+)/ack', path)
        if method == 'POST' and acknowledgment:
            result = self.care.acknowledge(acknowledgment.group(1))
            if result is None:
                raise KeyError(path)
            return result
        if method == 'GET' and path == '/api/v1/sensing':
            return self.sensing_report(verify_position=True)
        raise KeyError(path)

    def background(self, stop):
        while not stop.wait(0.5):
            try:
                self.scheduler.run_due()
                self.care.expire_due()
            except Exception as exc:
                LOG.error('Background task failed: %s', type(exc).__name__)

    def background_sensing(self, stop):
        while not stop.wait(0.5):
            try:
                self.sensing_report(verify_position=True, runtime_rollback=True)
            except (OSError, ValueError, sqlite3.Error) as exc:
                LOG.warning('CSI position monitoring failed: %s', type(exc).__name__)

    def background_state_rules(self, stop):
        if self.ha_registry is not None:
            return
        self.scheduler.reset_observation_baselines()
        while not stop.wait(0.5):
            try:
                self.scheduler.observe_rules(self.inventory.get_device_state)
            except Exception as exc:
                LOG.error('State rule polling failed: %s', type(exc).__name__)

    def refresh_home_catalog(self):
        snapshot = self.ha_registry.snapshot()
        if not snapshot['fresh']:
            return
        adapter = self.controller.client
        discovered = adapter.discover_catalog(registry_snapshot=snapshot)
        if self.ha_static_catalog is not None:
            configured = {row['entity_id']: row for row in self.ha_static_catalog}
            catalog = []
            for row in discovered:
                saved = configured.get(row['entity_id'])
                if saved is not None:
                    saved_caps = saved.get('capabilities', {})
                    discovered_caps = row['capabilities']
                    recorded = saved.get('supported_services', saved_caps.get('supported_services'))
                    merged = dict(discovered_caps)
                    if recorded is not None:
                        merged['supported_services'] = [service for service in discovered_caps['supported_services']
                                                        if service in recorded]
                    if saved.get('brightness_supported', saved_caps.get('brightness_supported')) is False:
                        merged['brightness_supported'] = False
                    named = dict(row, name=saved.get('name', row['name']),
                                 aliases=list(dict.fromkeys([*row['aliases'], *saved.get('aliases', [])])))
                    catalog.append({**saved, **named, 'supported_services': merged['supported_services'],
                                    'capabilities': merged, 'catalog_revision': snapshot['revision']})
        else:
            catalog = [{**row, 'catalog_revision': snapshot['revision']} for row in discovered]
        self.controller.catalog = catalog
        adapter.publish_catalog(catalog, snapshot['revision'])

    def background_registry(self, stop):
        def observe(previous, current):
            observed_at = self.ha_registry.update_time(current)
            try:
                self.scheduler.observe_transition(previous, {**current, 'observed_at': observed_at})
            except (OSError, ValueError, sqlite3.Error) as exc:
                LOG.warning('State rule event failed: %s', type(exc).__name__)

        self.ha_registry.on_state_change = observe
        self.ha_registry.run(stop, self.refresh_home_catalog,
                             lambda error: LOG.warning('Home Assistant registry unavailable: %s', error))

    def background_care(self, stop):
        while not stop.is_set():
            try:
                self.care_monitor.poll_once(stop=stop)
            except Exception as exc:
                LOG.error('SOS sensor polling failed: %s', type(exc).__name__)
            stop.wait(2)


class DemoHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, format, *args):
        pass

    def send_data(self, status, value, content_type='application/json'):
        data = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', content_type + '; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def read_body(self):
        length = int(self.headers.get('Content-Length', '0'))
        if not 0 <= length <= 32768:
            raise ValueError('request body too large')
        value = json.loads(self.rfile.read(length)) if length else {}
        if not isinstance(value, dict):
            raise ValueError('request body must be a JSON object')
        return value

    def identity(self, app):
        raw = self.headers.get('Authorization', '')
        token = raw.removeprefix('Bearer ') if raw.startswith('Bearer ') else ''
        if hmac.compare_digest(token.encode(), app.operator_key.encode()):
            session = self.headers.get('X-SenseHome-Session', '')
            if not SESSION.fullmatch(session):
                raise PermissionError('operator session required')
            return 'operator', session
        if hmac.compare_digest(token.encode(), app.tool_key.encode()):
            return 'tool', 'tool'
        return None, None

    def handle_request(self, method):
        app = self.server.app
        url = urlsplit(self.path)
        path = unquote(url.path)
        try:
            if method == 'GET' and path == '/healthz':
                self.send_data(200, {'status': 'ok'})
                return
            if method == 'GET' and path in STATIC:
                filename, content_type = STATIC[path]
                self.send_data(200, (Path(__file__).with_name('web') / filename).read_bytes(), content_type)
                return
            if method == 'GET' and path == '/mcp':
                self.send_response(405)
                self.send_header('Allow', 'POST')
                self.end_headers()
                return
            role, owner = self.identity(app)
            if role is None:
                self.send_data(401, {'error': '请输入有效的访问凭据。'})
                return
            body = self.read_body() if method == 'POST' else {}
            value = app.dispatch(method, path, parse_qs(url.query), body, role, owner)
            if value is None:
                self.send_response(202)
                self.end_headers()
                return
            self.send_data(200, value)
        except PermissionError:
            self.send_data(403, {'error': '该凭据或会话没有此操作的权限。'})
        except KeyError:
            self.send_data(404, {'error': '未找到设备、事件或回执。'})
        except (ValueError, TypeError) as exc:
            message = str(exc)
            if 'dependency changed' in message or 'state changed' in message:
                self.send_data(400, {
                    'error': '边缘安全护栏拦截：确认前检测到检查范围内设备状态已发生变化，旧提案已自动作废，请重新生成检查单。',
                    'code': 'state_drift_blocked',
                    'detail': message,
                })
            elif 'proposal expired' in message:
                self.send_data(400, {
                    'error': '提案已超过 30 秒确认有效期，请重新生成检查单。',
                    'code': 'proposal_expired',
                    'detail': message,
                })
            else:
                self.send_data(400, {'error': message})
        except (BrokenPipeError, ConnectionResetError):
            return
        except (HAError, OSError):
            self.send_data(503, {'error': '设备平台或本机服务暂不可用。'})
        except Exception as exc:
            LOG.error('Request failed: %s', type(exc).__name__)
            self.send_data(500, {'error': '请求处理失败。'})

    def do_GET(self):
        self.handle_request('GET')

    def do_POST(self):
        self.handle_request('POST')


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    parser = argparse.ArgumentParser(description='SenseHome Web Demo')
    parser.add_argument('--home', default='demo/web')
    parser.add_argument('--bind', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--ha-url')
    parser.add_argument('--planner', choices=('auto', 'local', 'deepseek', 'local-model'), default='auto')
    parser.add_argument('--local-model-port', type=int, default=18080)
    parser.add_argument('--local-model-name', default='qwen2.5-1.5b-instruct')
    parser.add_argument('--csi-csv', type=Path, help='Read one local ESP-CSI capture window')
    parser.add_argument('--csi-room', help='Room ID for replay without a capture manifest')
    parser.add_argument('--csi-observations', type=Path, help='Local CSI observation JSON file or directory')
    parser.add_argument('--csi-versions', type=Path, help='Local SQLite sensing-model version store')
    parser.add_argument('--csi-position-sensors', type=Path, help='Local JSON map from CSI room to HA position sensor')
    parser.add_argument('--csi-auto-rollback', action='store_true',
                        help='Rollback an approved sensing model after three verified position conflicts')
    args = parser.parse_args()
    try:
        csi_position_sensors = load(args.csi_position_sensors) if args.csi_position_sensors else None
    except (OSError, ValueError) as exc:
        parser.error(f'Unable to read CSI position sensor configuration: {exc}')
    operator_key = os.environ.get('SENSEHOME_OPERATOR_KEY')
    tool_key = os.environ.get('SENSEHOME_TOOL_KEY')
    if args.ha_url:
        workflow_url = os.environ.get('AGENTARTS_HOME_WORKFLOW_URL')
        runtime_key = os.environ.get('AGENTARTS_HOME_RUNTIME_KEY')
        result_path = os.environ.get('AGENTARTS_HOME_RESULT_PATH', 'proposal')
        workflow_mode = 'household'
        missing_settings = 'Set both AGENTARTS_HOME_WORKFLOW_URL and AGENTARTS_HOME_RUNTIME_KEY'
    else:
        workflow_url = os.environ.get('AGENTARTS_WORKFLOW_URL')
        runtime_key = os.environ.get('AGENTARTS_RUNTIME_KEY')
        result_path = os.environ.get('AGENTARTS_RESULT_PATH', 'proposal')
        workflow_mode = 'gateway'
        missing_settings = 'Set both AGENTARTS_WORKFLOW_URL and AGENTARTS_RUNTIME_KEY'
    workflow = deepseek = local_model = None
    try:
        if args.planner == 'deepseek':
            deepseek = DeepSeekPlanner.from_env()
        elif args.planner == 'local-model':
            local_model = LocalModelPlanner(args.local_model_port, model=args.local_model_name)
        elif args.planner == 'auto':
            if bool(workflow_url) != bool(runtime_key):
                raise ValueError(missing_settings)
            try:
                workflow_timeout = float(os.environ.get('AGENTARTS_TIMEOUT', '60'))
                if not 0 < workflow_timeout <= 300:
                    raise ValueError
            except ValueError:
                raise ValueError('AGENTARTS_TIMEOUT must be a number within (0, 300]') from None
            if workflow_url:
                workflow = AgentArtsWorkflow(workflow_url, runtime_key, result_path=result_path,
                                             timeout=workflow_timeout, mode=workflow_mode)
    except ValueError as exc:
        parser.error(str(exc))
    if args.bind not in ('127.0.0.1', 'localhost') and (not operator_key or not tool_key or args.ha_url):
        parser.error('Non-loopback software demo requires both configured keys. Home Assistant mode must bind locally.')
    if not operator_key:
        operator_key = secrets.token_urlsafe(18)
        print('Local operator key: ' + operator_key, flush=True)
    app = DemoApp(args.home, operator_key, tool_key or secrets.token_urlsafe(24), workflow=workflow,
                  deepseek=deepseek, local_model=local_model,
                  ha_url=args.ha_url, ha_token=os.environ.get('SENSEHOME_HA_TOKEN'), csi_csv=args.csi_csv,
                  csi_room=args.csi_room, csi_observations=args.csi_observations, csi_versions=args.csi_versions,
                  csi_position_sensors=csi_position_sensors, csi_auto_rollback=args.csi_auto_rollback)
    joint_url = os.environ.get('AGENTARTS_JOINT_URL')
    joint_key = os.environ.get('AGENTARTS_JOINT_KEY')
    if joint_url or joint_key:
        if args.ha_url or args.bind not in ('127.0.0.1', 'localhost') or not joint_url or not joint_key:
            parser.error('Joint reader requires loopback simulator, AGENTARTS_JOINT_URL and AGENTARTS_JOINT_KEY')
        app.joint_reader = AgentArtsWorkflow(joint_url, joint_key, mode='agent', timeout=45)
    stop = threading.Event()
    with ThreadingHTTPServer((args.bind, args.port), DemoHandler) as server:
        server.app = app
        workers = [
            threading.Thread(target=app.background, args=(stop,), daemon=True),
            threading.Thread(target=app.background_state_rules, args=(stop,), daemon=True),
        ]
        if app.ha_registry is not None:
            workers.append(threading.Thread(target=app.background_registry, args=(stop,), daemon=True))
        if app.care_monitor is not None:
            workers.append(threading.Thread(target=app.background_care, args=(stop,), daemon=True))
        if app.csi_auto_rollback:
            workers.append(threading.Thread(target=app.background_sensing, args=(stop,), daemon=True))
        for worker in workers:
            worker.start()
        print(f'SenseHome demo: http://{args.bind}:{server.server_port}/', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            for worker in workers:
                worker.join()


if __name__ == '__main__':
    main()
