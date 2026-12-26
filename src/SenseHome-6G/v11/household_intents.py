"""Parse a bounded local vocabulary and resolve versioned cloud intents at the edge."""

from datetime import datetime, timedelta
import math
import re
import unicodedata

from catalog_planner import (catalog_rules, command_variants, extension_dependencies,
                             guard_model_proposal, named_setting, relative_setpoint,
                             request_dependencies, spoken_degrees, spoken_integer)
from inventory import DEVICE_NAMES, room_names

NUMBER = r'[0-9零一二两三四五六七八九十百]+'
TURN_ON = r'打开|开启|拉开|接通|通电|开了|开'
TURN_OFF = r'关闭|关掉|关了|关上|拉上|合上|断电|关'
TIME = r'(今天|明天|今晚|明晚)(早上|上午|下午|晚上)?(' + NUMBER + r')点(' + NUMBER + r'|半)?(?:分)?'
_DURATION = rf'(?:{NUMBER}(?:秒钟?|分钟?|小时)|半小时|一刻钟)'
_DELAY_PREFIX = re.compile(rf'(?:(?:请你|麻烦|请)?在)?(?:(?P<before>{_DURATION})(?:以后|之后|后)|过(?P<after>{_DURATION}))[,，]?(.+)')
_DELAY_SUFFIX = re.compile(rf'(.+?)[,，]({_DURATION})(?:以后|之后|后)(?:再)?执行')
_CONDITION = re.compile(
    r'(?:(?:如果|若)(.+?)|(.+?)如果)(?:现在|目前)?(?:正|还|已经|是)?'
    r'(亮着|开着|亮了|亮的|关着|关了|熄灭)[，,]?(?:就)?(.+)'
)
_EXISTING_LIGHT = re.compile(r'(?:如果|若)(.+?)(?:还|仍)?有灯(?:亮着|开着)[，,]?(?:就)?(.+)')
_EVENT_RULE = re.compile(r'(?:当|每当)(.+?)(打开|开启|关闭|关上)(?:时|后)[，,]?(?:就)?(.+)')
_OTHER_AUTOMATION = re.compile(r'定时|如果|(?:若|当).+(?:就|时)|(?:每[天周月]|到点)|(?:小时|分钟|秒)(?:以后|之后|后)')


class IntentError(ValueError):
    def __init__(self, reason, *, candidates=(), batches=()):
        super().__init__(reason)
        self.candidates = candidates
        self.batches = batches


def normalize(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text)).strip('。.!?！')


def number(value):
    try:
        return spoken_integer(value)
    except ValueError:
        raise IntentError('请给出明确的时间或数值。') from None


def _room_names(device):
    return {normalize(name) for name in room_names(device)}


def _selection(area=None, name=None, capability=None, quantity='one'):
    return {key: value for key, value in dict(area=area, name=name, capability=capability,
                                                quantity=quantity).items() if value is not None}


def _step(selector, operation, value=None):
    result = dict(select=selector, operation=operation)
    if value is not None:
        result['value'] = value
    return result


def _action_text(text):
    for value in sorted(command_variants(text), key=len):
        try:
            setting = named_setting(value)
        except ValueError:
            raise IntentError('请给出明确的数值。') from None
        if setting:
            target, metric, magnitude = setting
            if metric.endswith('_delta'):
                raise IntentError('请为定时操作给出确定的目标数值。')
            capability = {'temperature': 'climate', 'position': 'cover', 'brightness': 'light',
                          'fan.set_percentage': 'fan', 'humidifier.set_humidity': 'humidifier'}.get(metric)
            return _step(_selection(name=target, capability=capability), 'set',
                         dict(unit='celsius' if capability == 'climate' else 'percent', magnitude=magnitude))
        for verb, operation in ((TURN_ON, 'on'), (TURN_OFF, 'off')):
            front = re.fullmatch(r'(?P<verb>' + verb + r')(?P<target>.+)', value)
            back = re.fullmatch(r'(?P<target>.+?)(?P<verb>' + verb + r')', value)
            action = front or back
            if action:
                capability = {'拉开': 'cover', '拉上': 'cover', '合上': 'cover',
                              '接通': 'switch', '通电': 'switch', '断电': 'switch'}.get(action['verb'])
                return _step(_selection(name=action['target'], capability=capability), operation)
    raise IntentError('请明确要定时操作的单个设备及动作。')


def _shared_power_steps(text):
    for value in sorted(command_variants(text), key=len):
        match = re.fullmatch(rf'(?P<verb>{TURN_ON}|{TURN_OFF})(?P<targets>.+)', value)
        if match is None:
            match = re.fullmatch(rf'(?P<targets>.+?)(?P<verb>{TURN_ON}|{TURN_OFF})', value)
        if match:
            targets = re.split(r'[、]|和|与|及', match['targets'].removesuffix('都').removesuffix('一起'))
            if 2 <= len(targets) <= 64 and all(targets):
                verb = match['verb']
                return [_action_text(verb + target) for target in targets]
    return None


def _intent_from_stated_relative_value(text):
    match = re.fullmatch(
        r'(.+?)(?:现在|目前|当前)?([0-9]{1,3})(%|度)(?:太亮了|太暗了|太低了|太高了)?[，,]?(?:帮我|给我)?(.+)',
        text,
    )
    if match is None:
        return None
    target, raw_base, unit, effect = match.groups()
    base = int(raw_base)
    effect = re.sub(r'^(?:再|继续)', '', effect)
    if unit == '%':
        change = re.fullmatch(rf'(?:亮度)?(提高|上升|增加|调高|调亮|降低|下降|减少|调低|调暗)({NUMBER})个百分点', effect)
        if change:
            amount = number(change[2])
            if not 1 <= amount <= 100:
                raise IntentError('请明确亮度变化的百分点。')
            delta = amount if change[1] in ('提高', '上升', '增加', '调高', '调亮') else -amount
        elif re.fullmatch(r'(?:调亮|变亮|更亮|亮)(?:一点|一些|点|些)?', effect):
            delta = 10
        elif re.fullmatch(r'(?:调暗|变暗|更暗|调低|降低|低|暗)(?:一点|一些|点|些)?', effect):
            delta = -10
        else:
            return None
        if not 0 <= base <= 100:
            raise IntentError('请给出 0% 到 100% 的亮度。')
        return dict(kind='control', steps=[_step(_selection(name=target, capability='light'), 'adjust',
                                                dict(unit='percent', magnitude=delta))])
    change = re.fullmatch(r'(调高|升高|提高|往上调|调低|降低|往下调)([0-9零一二两三四五六七八九十百]+)度', effect)
    if change is None:
        return None
    amount = number(change[2])
    if not 1 <= amount <= 100:
        raise IntentError('请明确温度变化的度数。')
    delta = amount if change[1] in ('调高', '升高', '提高', '往上调') else -amount
    return dict(kind='control', steps=[_step(_selection(name=target, capability='climate'), 'adjust',
                                            dict(unit='celsius', magnitude=delta))])


def _negated_selector(text):
    suffix = re.search(r'(?:不要动|不用动|别动|不要碰|别碰|不要断电|别断电|不要关|别关|不要开|别开|留着|保持原样)$', text)
    keep = re.fullmatch(r'保持(.+?)原样', text)
    if keep:
        target = keep[1]
    elif suffix:
        target = text[:suffix.start()]
    else:
        prefix = re.match(r'(?:先)?(?:不要动|别动|不要碰|别碰|不要关|别关|不要开|别开)(.+)', text)
        if prefix is None:
            return None
        target = prefix[1]
    target = target.removesuffix('都').removesuffix('全部')
    if not target or target.startswith(('其他', '其余', '别的', '剩下')):
        return None
    if re.search(r'(?:灯|灯光|照明|窗帘|帘子|插座|开关|空调|风扇|设备|门磁|传感器|电视)$', target):
        return {'name': target}
    return {'area': target}


_REQUEST = r'(?:请你|请|麻烦你|麻烦|帮我|帮忙|给我|劳驾){0,3}(?:把|将)?'
_DELTA_TARGET = r'(?P<target>[^,，、和与及;；]{1,64}?)'
_DELTA_MODIFIER = r'(?:再|继续|请|帮我|给我|能不能|能){0,3}'
_UP = frozenset(('提高', '调高', '升高', '往上调', '调亮', '上调', '增加', '加', '升', '升温', '高', '亮'))
_DIRECTIONS = r'提高|调高|升高|往上调|上调|增加|加|降低|调低|往下调|下调|减少|减'
_RELATIVE_LIGHT = re.compile(
    _REQUEST + _DELTA_TARGET + r'(?:的?亮度)?' + _DELTA_MODIFIER
    + rf'(?:(?P<verb>{_DIRECTIONS}|调亮|调暗)(?P<count>{NUMBER})个百分点'
    + r'|(?P<small>调亮|调暗|亮|暗)(?:一点|一些|点儿|点|些))(?:吧|吗|呗)?'
)
_RELATIVE_CLIMATE = re.compile(
    _REQUEST + _DELTA_TARGET + r'(?:的?温度)?' + _DELTA_MODIFIER
    + rf'(?P<verb>{_DIRECTIONS}|升温|降温|升|降|高|低)'
    + r'(?P<count>半|[0-9]{1,3}(?:\.[0-9]{1,3})?|[零一二两三四五六七八九十百]{1,8}'
    + r'(?:点[零一二三四五六七八九]{1,3})?)(?:摄氏)?度(?P<half>半)?(?:吧|吗|呗)?'
)


def _spoken_adjustment(value):
    """Keep relative units distinct. Resolve an absolute target only from a fresh device state."""
    match = _RELATIVE_LIGHT.fullmatch(value) or _RELATIVE_CLIMATE.fullmatch(value)
    if match is None:
        return None
    target = match['target']
    if not target.endswith(('灯', '灯光', '照明', '空调')) or (value.endswith('吗') and '能' not in value):
        return None  # Retain existing catalog and model paths for other names.
    if match.re == _RELATIVE_LIGHT:
        kind, unit = 'light', 'percent'
        verb = match['verb'] or match['small']
        magnitude = number(match['count']) if match['count'] else 10
    else:
        kind, unit, verb = 'climate', 'celsius', match['verb']
        count = match['count']
        if match['half'] and (count == '半' or re.search(r'[点.]', count)):
            raise IntentError('请明确温度调整幅度。')
        try:
            magnitude = 0.5 if count == '半' else spoken_degrees(count)
        except ValueError:
            raise IntentError('请明确温度调整幅度。') from None
        if match['half']:
            magnitude += 0.5
    if not 0 < magnitude <= 100:
        raise IntentError('请给出有效的变化幅度。')
    delta = magnitude if verb in _UP else -magnitude
    return dict(kind='control', steps=[_step(
        _selection(name=target, capability=kind), 'adjust', dict(unit=unit, magnitude=delta))])


def _sensor_list(value):
    """Parse an explicitly read-only list; keep every sensor independently scoped."""
    value = re.sub(r'^(?:跳过写操作|别碰设备|不控制设备|不用操作)[,，]', '', value)
    value = re.sub(r'[,，](?:不控制设备|别碰设备|不要执行操作|不用操作)$', '', value)
    match = re.fullmatch(
        r'(?:请|麻烦|帮我)?(?:查一下|查下|报一下|只查|查查|看看|查询|查看)([^,，;；]+?)'
        r'(?:(?:现在|目前)?(?:分别|各自)(?:是什么|是多少|的状态))?', value)
    if not match:
        return None
    steps = []
    for name in re.split(r'和|及|与|、', match[1]):
        sensor = re.fullmatch(r'(.+?)?的?(门磁|温度|室温|湿度)', name)
        if not sensor or len(steps) >= 8:
            return None
        area, label = sensor.groups()
        if label == '门磁':
            if area and area.endswith(('门', '的入户')):
                selector = _selection(name=name, capability='binary_sensor.door')
            else:
                selector = _selection(area=area, capability='binary_sensor.door')
        else:
            selector = _selection(area=area, capability='sensor.humidity' if label == '湿度' else 'sensor.temperature')
        steps.append(_step(selector, 'read'))
    return dict(kind='query', steps=steps)


def spoken_query(value):
    """Only match complete questions. Never turn a query into a control."""
    sensors = _sensor_list(value)
    if sensors:
        return sensors
    question = re.sub(r'^(?:请问|帮我|帮忙|麻烦|请|能不能|能查到|告诉我|看看|看一下|查查|查一下|查一查){1,4}', '', value)
    match = re.fullmatch(
        r'(?:现在的?|目前的?)?([^,，]{1,48}?)(?:现在|目前)?的?(?:室温|温度)(?:现在|目前)?'
        r'(?:有|是)?(?:多少|几)(?:摄氏)?度?', question)
    if not match and question != value:
        match = re.fullmatch(r'([^,，]{1,48}?)(?:现在|目前)?(?:的?(?:室温|温度)|(?:有|是)?(?:多少|几)(?:摄氏)?度)', question)
    if match and not re.search(r'空调|设定|设置|设在|和|与|及|、', match[1]):
        area = match[1].removesuffix('里').removesuffix('内').removesuffix('中')
        return dict(kind='query', steps=[_step(_selection(area=area, capability='sensor.temperature'), 'read')])
    match = re.fullmatch(
        r'([^,，]{1,100}?)(?:现在|目前)?(?:的)?'
        r'(?:(?:还)?(?:亮不亮|开没开|关没关|开着没有|亮着没有|通电没有|有电没有|有电没)'
        r'|(?:有没有|是不是|是否|是)(?:还|已经)?(?:通电|关好|打开|开着|关着|关闭|关了|开了|亮着)的?'
        r'|还(?:开着|亮着|关着|通电)(?=[吗么呀呢])'
        r'|(?:亮度|开度)(?:是|有)多少|设了多少(?:摄氏)?度|各自的状态)(?:吗|么|呀|呢)?', question)
    if not match and question != value:
        match = re.fullmatch(r'([^,，]{1,100}?)(?:现在|目前)的?状态(?:呢|呀)?', question)
    if match:
        targets = re.split(r'[、]|和|及|与|跟', match[1])
        if not all(targets) or len(targets) > 8:
            raise IntentError('请分组指定需要查询的设备。')
        capability = ('light' if '亮度' in question else 'cover' if '开度' in question else
                      'climate' if '设了多少' in question else None)
        def selector(name):
            if name.endswith('的门磁'):
                return _selection(area=name[:-3], capability='binary_sensor.door')
            if name.endswith('门'):
                return _selection(name=name, capability='binary_sensor.door')
            return _selection(name=name, capability=capability)
        return dict(kind='query', steps=[_step(selector(name), 'read') for name in targets])
    return None


_ALL_LIGHTS = (r'(?:(?:全屋|全家)(?:的)?(?:其他|其余|所有|全部)?|别处|'
               r'(?:所有|全部|其他|其余|剩下)(?:房间|区域|地方)?)(?:的)?灯(?:光)?')
_OFF = r'(?:关掉|关闭|关上|关了|关|熄灭|熄掉)'
_LIGHT_SHUTDOWN = re.compile(
    _REQUEST + rf'(?:{_ALL_LIGHTS}(?:一起|都|全部|全都|全)?{_OFF}|{_OFF}{_ALL_LIGHTS}|全屋关灯)(?:吧)?')


def light_exclusion_intent(value):
    """Require a complete whole-home light scope and a nonempty, fully resolvable exception list."""
    clauses = re.split(r'[，,;；]', value)
    if len(clauses) == 1:
        boundary = re.fullmatch(r'(除了?.+?(?:以外|之外|外))(.+)', value)
        if boundary:
            clauses = list(boundary.groups())
    if len(clauses) != 2:
        return None
    for instruction, exception in (clauses, clauses[::-1]):
        if not _LIGHT_SHUTDOWN.fullmatch(instruction):
            continue
        match = (re.fullmatch(r'(.+?)(?:除外|别动|别碰|保持原样|照旧|维持原状|不要动|留着|别关|不要关)', exception)
                 or re.fullmatch(r'(?:除了?|保留|别关|不要关)(.+?)(?:之外|以外|外)?', exception))
        if not match:
            continue
        names = re.split(r'和|及|与|跟|、', match[1])
        if not all(names) or len(names) > 25:
            raise IntentError('请明确需要保留的灯或房间。')
        selectors = []
        for name in names:
            if name.endswith(('灯', '灯光', '照明')):
                selectors.append(dict(name=name, capability='light'))
            else:
                selectors.append(dict(area=name, capability='light'))
        return dict(kind='control', steps=[_step(_selection(capability='light', quantity='all'), 'off')],
                    exclude=selectors)
    return None


def protected_light_ids(value, devices):
    """Bind every exception to live catalog entries, including shared room suffixes."""
    plan = light_exclusion_intent(value)
    if not plan:
        return None
    return {item['entity_id'] for selector in plan['exclude']
            for item in _select({**selector, 'quantity': 'all'}, devices, {})}


def _explicit_exclusion_intent(text):
    clauses = re.split(r'[，,]', text)
    if len(clauses) != 2:
        return None
    left, right = clauses
    for positive, negative in ((left, right), (right, left)):
        excluded = _negated_selector(negative)
        keep_others = re.fullmatch(r'(?:其他|其余|别的|剩下)(?:灯|设备)(?:都)?(?:不要动|别动|不要碰|别碰)', negative)
        if excluded is None and not keep_others:
            continue
        positive = re.sub(r'^只(?:把|将)?', '', positive)
        whole_home = re.fullmatch(r'(?:把)?(?:所有|全部|全屋(?:的)?)灯(?:都|全部)?(?:关掉|关闭|关)', positive)
        reverse_home = re.fullmatch(r'(?:关掉|关闭|关)(?:所有|全部|全屋(?:的)?)灯', positive)
        if whole_home or reverse_home:
            if keep_others:
                raise IntentError('请明确哪些灯需要保留。')
            step = _step(_selection(capability='light', quantity='all'), 'off')
        else:
            if re.search(r'(?:已经|还|正|亮着|开着)', positive):
                continue
            if re.search(r'和|及|与|、', positive):
                power = re.fullmatch(_REQUEST + rf'({TURN_ON}|{TURN_OFF})(.+)', positive)
                reverse = re.fullmatch(_REQUEST + rf'(.+?)(?:都|一起)?({TURN_ON}|{TURN_OFF})(?:一下)?', positive)
                if not (power or reverse):
                    continue
                verb, group = power.groups() if power else (reverse[2], reverse[1])
                if verb not in ('开', '打开', '开启', '关', '关了', '关闭', '关掉', '关上'):
                    continue
                names = re.split(r'和|及|与|、', group)
                if not all(names) or len(names) > 8 or not names[-1].endswith(('灯', '照明', '灯光')):
                    continue
                selectors = [(_selection(name=name, capability='light') if name.endswith(('灯', '灯光', '照明'))
                              else _selection(area=name, capability='light')) for name in names]
                operation = 'on' if re.fullmatch(TURN_ON, verb) else 'off'
                return dict(kind='control', steps=[_step(s, operation) for s in selectors],
                            exclude=[excluded] if excluded else [])
            if '都' in positive:
                continue
            try:
                step = _action_text(positive)
            except IntentError:
                continue
        return dict(kind='control', steps=[step], exclude=[excluded] if excluded else [])
    return None


def _duration_seconds(value):
    if value == '半小时':
        return 1800
    if value == '一刻钟':
        return 900
    match = re.fullmatch(rf'({NUMBER})(秒钟?|分钟?|小时)', value)
    multiplier = {'秒': 1, '秒钟': 1, '分': 60, '分钟': 60, '小时': 3600}[match[2]]
    return number(match[1]) * multiplier


def _immediate_condition(value):
    match = _EXISTING_LIGHT.fullmatch(value) or _CONDITION.fullmatch(value)
    if not match:
        return None
    if match.re == _EXISTING_LIGHT:
        observed, action_text = match.groups()
        observed += '灯'
        state = 'on'
    else:
        leading, trailing, predicate, action_text = match.groups()
        observed = leading or trailing
        state = 'off' if predicate in ('关着', '关了', '熄灭') else 'on'
    action = _action_text(action_text)
    target = action['select']['name']
    operation = 'on' if state == 'off' else 'off'
    if action['operation'] != operation or target not in ('它', observed, observed.replace('的灯', '灯')):
        raise IntentError('请明确需要核对并操作的同一盏灯。')
    return dict(kind='control', steps=[_step(_selection(name=observed, capability='light'), operation)],
                condition={'state': state})


def parse_local_intent(text):
    value = normalize(text)
    stated_relative = _intent_from_stated_relative_value(value)
    if stated_relative is not None:
        return stated_relative
    match = _DELAY_PREFIX.fullmatch(value)
    if match:
        return dict(kind='automation', steps=_shared_power_steps(match[3]) or [_action_text(match[3])], trigger=dict(
            type='delay', seconds=_duration_seconds(match['before'] or match['after'])))
    match = _DELAY_SUFFIX.fullmatch(value)
    if match:
        return dict(kind='automation', steps=_shared_power_steps(match[1]) or [_action_text(match[1])], trigger=dict(
            type='delay', seconds=_duration_seconds(match[2])))
    match = re.fullmatch(TIME + r'(.+)', value)
    if match:
        hour = number(match[3])
        if ('晚' in match[1] or match[2] in ('下午', '晚上')) and 1 <= hour <= 11:
            hour += 12
        return dict(kind='automation', steps=[_action_text(match[5].lstrip(',，'))],
                    trigger=dict(type='local_time', day=int(match[1].startswith('明')), hour=hour,
                                 minute=30 if match[4] == '半' else number(match[4] or '零')))
    conditional = _immediate_condition(value)
    if conditional:
        return conditional
    match = _EVENT_RULE.fullmatch(value)
    if match:
        return dict(kind='automation', steps=[_action_text(match[3])],
                    trigger=dict(type='state_event', name=match[1], opening=match[2] in ('打开', '开启')))
    compound = spoken_query(value) or _spoken_adjustment(value) or light_exclusion_intent(value)
    if compound is not None:
        return compound
    match = re.fullmatch(r'(?:现在|目前)?(?:家里|家中|全屋)(?:现在|还有)?(?:哪些|哪几盏)灯(?:还|仍)?(?:亮着|开着)', value)
    if match:
        return dict(kind='query', steps=[_step(_selection(capability='light', quantity='all'), 'read')],
                    condition={'state': 'on'})
    match = re.fullmatch(
        r'(.+?)(?:里|内|中|上)?(?:(?:现在)?(?:还有|有没有|有)(?:什么|哪盏|哪些)?灯'
        r'(?:还)?(?:亮着|开着)(?:吗|没)?|(?:的)?灯(?:现在)?(?:是不是)?(?:还)?(?:亮着|开着)(?:吗|几盏|没)?)',
        value,
    )
    if match:
        return dict(kind='query', steps=[_step(_selection(area=match[1], capability='light', quantity='all'), 'read')],
                    condition={'state': 'on'})
    match = re.fullmatch(
        r'(?:请问)?(?:现在|目前)?((?:(?!空调|设定|设置|设在).)+?)(?:里|内|中)?'
        r'(?:的?(?:室温|温度))?(?:现在|目前)?(?:有|是)?(?:多少|几)(?:摄氏)?度', value,
    ) or re.fullmatch(
        r'(?:请问)?(?:现在|目前)?(.+?)(?:里|内|中)?的?(?:室温|温度)(?:现在|目前)?(?:有|是)?多少', value,
    )
    if match:
        return dict(kind='query', steps=[_step(_selection(area=match[1], capability='sensor.temperature'), 'read')])
    match = re.fullmatch(r'(?:请问|看看)?(.+?门磁)(?:现在)?(?:是不是|是否|是)?(?:开着|关着|打开|关闭)的?吗?', value)
    if match:
        area, separator, _ = match[1].partition('的门磁')
        return dict(kind='query', steps=[_step(
            _selection(area=area if separator else None, name=None if separator else match[1],
                       capability='binary_sensor.door'), 'read')])
    match = re.fullmatch(r'(.+?)(?:太暗(?:啦|了)?|有点暗)[，,](?:给我|帮我)?(?:再)?亮一点', value)
    if match:
        return dict(kind='control', steps=[_step(_selection(area=match[1], capability='light.brightness'),
                                                 'adjust', dict(unit='percent', magnitude=10))])
    match = re.fullmatch(r'(.+?)的?灯(?:光)?(?:再)?(亮|暗)一点[,，](.+?)(?:别动|保持原样)', value)
    if match:
        amount = 10 if match[2] == '亮' else -10
        return dict(kind='control', exclude=[{'area': match[3]}], steps=[
            _step(_selection(area=match[1], capability='light.brightness'),
                  'adjust', dict(unit='percent', magnitude=amount)),
        ])
    match = re.fullmatch(r'(?:先)?(?:别碰|不要动|别动)(.+?)[，,](?:把|将)(.+?)(?:已经|还|正)?亮着的灯(?:都)?关掉', value)
    if match:
        areas = re.split(r'和|与|、', match[2])
        return dict(kind='control', exclude=[{'area': match[1]}],
                    steps=[_step(_selection(area=area, capability='light', quantity='all'), 'off') for area in areas],
                    condition={'state': 'on'})
    match = re.fullmatch(
        r'(?:请)?(?:帮我)?(?:把|将)?全屋(?:里|的)?(?:所有|全部)?(?:的)?灯(?:光)?(?:一起|都)?(?:关闭|关掉|关上|关)'
        r'(?:[,，](.+?)(?:别动|保持原样))?', value,
    )
    if match:
        return dict(kind='control', steps=[_step(_selection(capability='light', quantity='all'), 'off')],
                    exclude=[{'area': match[1]}] if match[1] else [])
    exclusion_intent = _explicit_exclusion_intent(value)
    if exclusion_intent is not None:
        return exclusion_intent
    if value.count('、') >= 7:
        steps = _shared_power_steps(value)
        if steps and len(steps) > 8:
            return dict(kind='control', steps=steps)
    return None


def explicit_automation(text):
    return bool(_OTHER_AUTOMATION.search(normalize(text)))


def _select(selector, devices, references):
    if not isinstance(selector, dict) or set(selector) - {'area', 'name', 'capability', 'quantity', 'ref'}:
        raise IntentError('设备选择器格式无效。')
    for field in ('area', 'name', 'capability', 'ref'):
        if field in selector and (not isinstance(selector[field], str) or not selector[field].strip()):
            raise IntentError('设备选择器包含空值或非法字段。')
    if not any(field in selector for field in ('area', 'name', 'capability', 'ref')):
        raise IntentError('请明确房间或设备。')
    ref = selector.get('ref')
    if ref is not None:
        if ref not in references:
            raise IntentError('本次请求没有对应的设备引用。')
        devices = [device for device in devices if device['entity_id'] == references[ref]]
    area, name = (normalize(selector.get(key, '')) for key in ('area', 'name'))
    domain, _, metric = selector.get('capability', '').partition('.')
    matches = []
    for device in devices:
        rooms = _room_names(device)
        if (area and area not in rooms) or (domain and device['kind'] != domain):
            continue
        if domain in ('sensor', 'binary_sensor') and metric and device.get('device_class') != metric:
            continue
        if name:
            names = {normalize(v) for v in (device['name'], *device.get('aliases', ()))}
            if domain == 'binary_sensor' and metric == 'door':
                names.update({n.removesuffix('磁') for n in names if n.endswith('门磁')})
            kinds = {label for label, kind in DEVICE_NAMES.items() if device['kind'] == kind}
            if device['kind'] == 'light':
                kinds.update(('那盏灯', '这盏灯'))
            qualified = {r + sep + n for r in rooms for sep in ('', '的', '里的') for n in names | kinds}
            if name not in names | kinds | qualified:
                continue
        matches.append(device)
    quantity = selector.get('quantity', 'one')
    if quantity not in ('one', 'all'):
        raise IntentError('请明确设备数量。')
    if not matches:
        raise IntentError('目录中找不到匹配的设备。')
    if len(matches) > 1 and quantity == 'one':
        raise IntentError('找到多台设备，请在列表中选择。', candidates=matches)
    return matches


def _make_action(device, step, state):
    if device['access'] != 'control' or not device['available']:
        raise IntentError(f'{device["name"]}当前不可控或离线。')
    operation = step['operation']
    kind = device['kind']
    data = {}
    if operation in ('on', 'off'):
        if 'value' in step:
            raise IntentError('开关操作不接受数值。')
        if kind == 'cover':
            service = 'cover.open_cover' if operation == 'on' else 'cover.close_cover'
        else:
            service = f'{kind}.turn_{operation}'
    else:
        value = step.get('value')
        if operation not in ('set', 'adjust') or not isinstance(value, dict) or set(value) != {'magnitude', 'unit'}:
            raise IntentError('请给出受支持的操作、数值和单位。')
        magnitude = value['magnitude']
        if type(magnitude) not in (int, float) or not -1000 <= magnitude <= 1000 or not math.isfinite(magnitude):
            raise IntentError('数值不在允许范围内。')
        if kind == 'light' and value['unit'] == 'percent' and type(magnitude) is int:
            if operation == 'adjust':
                brightness = state.get('attributes', {}).get('brightness')
                if state.get('state') != 'on' or type(brightness) not in (int, float) or not 1 <= brightness <= 255:
                    raise IntentError('当前无法确认灯的亮度，请指定目标百分比。')
                magnitude = min(100, max(1, round(100 * brightness / 255) + magnitude))
            if not 1 <= magnitude <= 100:
                raise IntentError('请指定 1% 到 100% 的亮度。')
            service, data = 'light.turn_on', {'brightness_pct': magnitude}
        elif kind == 'cover' and operation == 'set' and value['unit'] == 'percent' and type(magnitude) is int:
            service, data = 'cover.set_cover_position', {'position': magnitude}
        elif kind == 'fan' and operation == 'set' and value['unit'] == 'percent' and type(magnitude) is int:
            service, data = 'fan.set_percentage', {'percentage': magnitude}
        elif kind == 'humidifier' and operation == 'set' and value['unit'] == 'percent' and type(magnitude) is int:
            service, data = 'humidifier.set_humidity', {'humidity': magnitude}
        elif kind == 'climate' and value['unit'] == 'celsius':
            if operation == 'adjust':
                magnitude = relative_setpoint('temperature_delta', magnitude, state)
            service, data = 'climate.set_temperature', {'temperature': magnitude}
        else:
            raise IntentError('此设备或操作不支持该单位。')
    if service not in device['supported_services']:
        raise IntentError(f'{device["name"]}不支持该动作。')
    return {'entity_id': device['entity_id'], 'service': service, 'data': data}


def resolve_intent(intent, inventory, controller, *, references=None, scoped=False, allow_batches=False):
    if not isinstance(intent, dict) or set(intent) - {
            'schema_version', 'kind', 'steps', 'exclude', 'condition', 'trigger', 'reason'}:
        raise IntentError('意图字段不符合协议。')
    if type(intent.get('schema_version', 1)) is not int or intent.get('schema_version', 1) != 1:
        raise IntentError('当前网关不支持这个意图版本。')
    kind = intent.get('kind')
    if kind == 'clarify':
        raise IntentError('请补充具体房间、设备、动作或数值。')
    steps = intent.get('steps')
    if (kind not in ('control', 'query', 'automation') or not isinstance(steps, list)
            or not 1 <= len(steps) <= (64 if allow_batches else 8)):
        raise IntentError('意图或动作数量不受支持。')
    exclusions = intent.get('exclude', [])
    condition = intent.get('condition')
    if (not isinstance(exclusions, list) or len(exclusions) > 25 or
            condition not in (None, {'state': 'on'}, {'state': 'off'})):
        raise IntentError('排除范围或即时条件不受支持。')
    trigger = intent.get('trigger') or {'type': 'immediate'}
    if not isinstance(trigger, dict) or (kind != 'automation' and trigger != {'type': 'immediate'}):
        raise IntentError('即时操作与定时任务必须分开确认。')
    all_devices = inventory.list_devices()
    refs = references or {}
    devices = [d for d in all_devices if d['entity_id'] in refs.values()] if scoped else all_devices
    excluded = set()
    for selector in exclusions:
        if not isinstance(selector, dict):
            raise IntentError('排除项无效。')
        excluded.update(d['entity_id'] for d in _select({**selector, 'quantity': 'all'}, all_devices, refs))
    actions, observations, watched, preserved, skipped = [], [], {}, {}, {}
    seen = set()
    for step in steps:
        if not isinstance(step, dict) or not {'select', 'operation'} <= set(step) or set(step) - {'select', 'operation', 'value'}:
            raise IntentError('动作格式不符合协议。')
        if (kind == 'query') != (step['operation'] == 'read'):
            raise IntentError('查询和控制必须使用各自的意图。')
        for device in _select(step['select'], devices, refs):
            eid = device['entity_id']
            if eid in excluded:
                preserved[eid] = dict(entity_id=eid, reason='按指令保留')
                continue
            if eid in seen:
                raise IntentError('同一设备出现多次，请将动作分开。')
            seen.add(eid)
            if kind == 'query':
                state = inventory.get_device_state(eid)
                if condition is None or state.get('state') in (condition['state'], 'unknown', 'unavailable'):
                    observations.append(dict(entity_id=eid))
                continue
            if not device.get('supported_services'):
                raise IntentError(f'{device["name"]}只支持状态查询，不能执行控制。')
            state = controller.snapshot([eid])[eid]
            watched[eid] = state
            if state.get('state') in ('unknown', 'unavailable') or state.get('read_error_type'):
                raise IntentError(f'{device["name"]}的状态无法确认。')
            if condition is not None and state['state'] != condition['state']:
                skipped[eid] = dict(entity_id=eid, reason='即时条件未满足')
                continue
            actions.append(_make_action(device, step, state))
    if len(actions) > 8 and not allow_batches:
        target_ids = {action['entity_id'] for action in actions}
        targets = [{'name': d['name'], 'room': d['room']} for d in devices if d['entity_id'] in target_ids]
        raise IntentError('目标超过 8 台。请按下列范围分批，每批重新确认。',
                          batches=[targets[index:index + 8] for index in range(0, len(targets), 8)])
    if kind == 'control' and not actions and preserved and not skipped:
        raise IntentError('所有目标都在保留范围内，请明确要操作的设备。')
    message = ('已生成待确认操作。' if actions else
               '已读取匹配设备的状态。' if observations else
               '没有满足条件的可执行动作。')
    candidate = dict(result_kind='proposal' if actions else 'read_only_report', actions=actions, reason=message,
                     checklist=dict(observations=observations, preserved=list(preserved.values()),
                                    skipped=list(skipped.values())))
    return candidate, watched, trigger


def resolve_observation_trigger(trigger, inventory):
    if set(trigger) != {'type', 'name', 'opening'} or not isinstance(trigger['name'], str) or type(trigger['opening']) is not bool:
        raise IntentError('触发器字段不受支持。')
    device, = _select(_selection(name=trigger['name']), inventory.list_devices(), {})
    state_values = {'binary_sensor': ('on', 'off'), 'cover': ('open', 'closed'),
                    'light': ('on', 'off'), 'switch': ('on', 'off')}
    states = state_values.get(device['kind'])
    if states is None:
        raise IntentError('当前只支持已登记的开合或开关状态触发。')
    return {'entity_id': device['entity_id'], 'target_state': states[0 if trigger['opening'] else 1],
            'room': device['room'], 'name': device['name']}


def validate_control_grounding(text, actions, controller, states):
    """Cross-check explicit rule-supported requests and bind model targets to the original utterance."""
    if not actions:
        return
    catalog = controller.catalog
    dependency_ids = set(request_dependencies(text, catalog) or extension_dependencies(text, catalog) or ())
    missing = dependency_ids - set(states)
    snapshots = {**states, **controller.snapshot(missing)} if missing else states
    view = dict(request=text, catalog=catalog, states=snapshots)
    payload = dict(result_kind='proposal', actions=actions, reason='核对云端操作')
    baseline = catalog_rules(view)
    expected = baseline if baseline['result_kind'] == 'proposal' else guard_model_proposal(payload, view)
    if expected['result_kind'] != 'proposal' or expected['actions'] != actions:
        raise IntentError('当前无法独立核实原指令中的设备、方向或数值，请明确后重试。')
    states.update({entity: snapshots[entity] for entity in dependency_ids if entity in snapshots})


def validate_query_grounding(text, candidate, inventory):
    """Keep the suggested read targets inside rooms and device types the user named."""
    text = normalize(text)
    devices = inventory.list_devices()
    mentioned_rooms = {device['room'] for device in devices
                       if any(name in text for name in _room_names(device))}
    whole_home = any(word in text for word in ('全屋', '全家', '家里所有'))
    kind_words = {
        'light': ('灯', '照明'), 'cover': ('窗帘', '百叶帘'), 'switch': ('插座', '开关'),
        'fan': ('风扇', '排风'), 'climate': ('空调',), 'humidifier': ('加湿器',),
        'media_player': ('电视', '音响', '播放器'), 'camera': ('摄像头', '监控'),
        'binary_sensor': ('门磁', '窗磁', '门关', '门开', '人体传感器'),
    }
    observations = {item['entity_id'] for item in candidate['checklist']['observations']}
    for device in devices:
        if device['entity_id'] not in observations:
            continue
        names = (device['name'], *device.get('aliases', ()))
        named = any(normalize(name) in text for name in names if normalize(name))
        kind = device['kind']
        words = kind_words.get(kind, ())
        if kind == 'sensor' and '温度' in device['name']:
            words = ('温度', '几度', '多少度')
        elif kind == 'sensor' and '湿度' in device['name']:
            words = ('湿度', '多湿')
        area_known = device['room'] in mentioned_rooms
        if (not whole_home and mentioned_rooms and not area_known
                or not named and not ((area_known or whole_home) and any(word in text for word in words))):
            raise IntentError('当前无法核对这项查询与原指令的设备范围，请明确房间和设备。')


def local_time_at(trigger, now, zone):
    if set(trigger) != {'type', 'day', 'hour', 'minute'} or any(
            type(trigger[key]) is not int for key in ('day', 'hour', 'minute')) or trigger['day'] not in (0, 1):
        raise IntentError('时间格式或日期不受支持。')
    date = (datetime.fromtimestamp(now, zone) + timedelta(days=trigger['day'])).date()
    value = datetime(date.year, date.month, date.day, trigger['hour'], trigger['minute'], tzinfo=zone)
    earlier, later = value.replace(fold=0), value.replace(fold=1)
    if earlier.utcoffset() != later.utcoffset():
        raise IntentError('该时间处在时区切换区间，请指定另一时间。')
    return value
