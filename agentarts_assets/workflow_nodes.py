"""AgentArts Python node functions, independent of the model and network."""
import json


def m1(args: dict) -> dict:
    items = args.get('content')
    if isinstance(items, list):
        text = [x.get('text') for x in items if isinstance(x, dict) and x.get('text')]
        if text:
            return {'observed': '\n'.join(text)}
    return {'observed': json.dumps(items, ensure_ascii=False)}


def inspection(args: dict) -> dict:
    data = json.loads(args.get('content') or '{}')
    if not data.get('read_id') or not data.get('states'):
        return {'observed': 'null'}
    return {'observed': json.dumps(data, ensure_ascii=False)}
