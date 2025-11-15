
import os
import json
import re
import requests
from typing import Any, Optional
import azure.functions as func
from utils.logger import get_logger
import traceback
from datetime import datetime
from copy import deepcopy
from urllib.parse import quote_plus



_LOCAL_CONFIG = {}
_CONFIG_PATH = os.path.join(os.path.dirname(__file__), 'config.json')
try:
    if os.path.exists(_CONFIG_PATH):
        with open(_CONFIG_PATH, 'r', encoding='utf-8') as _f:
            _LOCAL_CONFIG = json.load(_f)
except Exception:
    
    _LOCAL_CONFIG = {}

logger = get_logger('ProcessFunctions')


class RedisClientPlaceholder:
    def __init__(self):
        self.store = {}

    def get(self, key: str) -> Optional[Any]:
        
        return self.store.get(key)

    def set(self, key: str, value: Any, ex: Optional[int] = None):
        
        self.store[key] = value


class CosmosClientPlaceholder:
    def __init__(self):
        self.store = {}

    def get_document(self, key: str) -> Optional[dict]:
        
        return self.store.get(key)

    def upsert_document(self, key: str, doc: dict):
        self.store[key] = doc



_redis = RedisClientPlaceholder()
_cosmos = CosmosClientPlaceholder()


DURABLE_TRIGGER_URL = os.environ.get('DURABLE_TRIGGER_URL', _LOCAL_CONFIG.get('durable_trigger_url', 'http://localhost:7071/api/external/durable-start'))


LIST_KEYS = {
    'citating': _LOCAL_CONFIG.get('list_keys', {}).get('citating', ['citatingPapers', 'citedBy']),
    'references': _LOCAL_CONFIG.get('list_keys', {}).get('references', ['referredPapers', 'referencing'])
}


COMPUTED_FLAGS = {
    'citating': _LOCAL_CONFIG.get('computed_flag_names', {}).get( 'citating','computedCitating'),
    'references': _LOCAL_CONFIG.get('computed_flag_names', {}).get( 'references','computedReferences')
}


REDIS_URL = os.environ.get('REDIS_URL', _LOCAL_CONFIG.get('redis_url', ''))
UPSTASH_REST_URL = os.environ.get('UPSTASH_REST_URL', _LOCAL_CONFIG.get('upstash', {}).get('rest_url', ''))
UPSTASH_TOKEN = os.environ.get('UPSTASH_TOKEN', _LOCAL_CONFIG.get('upstash', {}).get('token', ''))
COSMOS_ENDPOINT = os.environ.get('COSMOS_ENDPOINT', _LOCAL_CONFIG.get('cosmos_endpoint', ''))
COSMOS_KEY = os.environ.get('COSMOS_KEY', _LOCAL_CONFIG.get('cosmos_key', ''))
COSMOS_CONNECTION_STRING = os.environ.get('COSMOS_CONNECTION_STRING', _LOCAL_CONFIG.get('cosmos', {}).get('connection_string', ''))
COSMOS_DB = os.environ.get('COSMOS_DB', _LOCAL_CONFIG.get('cosmos', {}).get('database', ''))
COSMOS_CONTAINER = os.environ.get('COSMOS_CONTAINER', _LOCAL_CONFIG.get('cosmos', {}).get('container', ''))


def _extract_doi_id(doi_input: str) -> str:
    if not doi_input:
        return ''
    doi_input = doi_input.strip()
    
    m = re.search(r'doi\.org/(.+)$', doi_input, flags=re.I)
    if m:
        return m.group(1).strip()
    
    doi_input = re.sub(r'^doi:\s*', '', doi_input, flags=re.I)
    
    doi_input = re.sub(r'^https?://', '', doi_input)
    
    return doi_input


def _trigger_durable_for_doi(doi_id: str, requestFor: Optional[str] = None) -> bool:

    try:
        payload = {'doi': doi_id}
        if requestFor:
            payload['requestFor'] = requestFor
        headers = {'Content-Type': 'application/json'}
        resp = requests.post(DURABLE_TRIGGER_URL, json=payload, headers=headers, timeout=10)
        logger.info(f'trigger_durable_for_doi: POST {DURABLE_TRIGGER_URL} returned {resp.status_code} (doi={doi_id}, requestFor={requestFor})')
        return resp.status_code in (200, 202)
    except Exception:
        
        logger.error(f'Failed to trigger durable orchestration for doi={doi_id} requestFor={requestFor}\n{traceback.format_exc()}')
        return False


def _upstash_get(key: str) -> Optional[Any]:

    if not UPSTASH_REST_URL or not UPSTASH_TOKEN:
        return None
    try:
        key_enc = quote_plus(key)
        url = UPSTASH_REST_URL.rstrip('/') + f"/get/{key_enc}"
        headers = {'Authorization': f'Bearer {UPSTASH_TOKEN}'}
        resp = requests.get(url, headers=headers, timeout=5)
        logger.debug(f"_upstash_get: GET {url} -> status={resp.status_code}")
        if resp.status_code != 200:
            return None
        data = resp.json().get('result')
        
        if isinstance(data, str):
            try:
                return json.loads(data)
            except Exception:
                return data
        return data
    except Exception:
        logger.error(f"_upstash_get: error querying upstash for key={key} \n{traceback.format_exc()}")
        return None


def _get_redis_like_value(key: str) -> Optional[Any]:

    if UPSTASH_REST_URL and UPSTASH_TOKEN:
        val = _upstash_get(key)
        if val is not None:
            logger.info(f"_get_redis_like_value: hit upstash for key={key}")
            return val
        logger.info(f"_get_redis_like_value: upstash miss for key={key}")

    
    try:
        return _redis.get(key)
    except Exception:
        import traceback as _tb
        tb = _tb.format_exc()
        logger.debug(f"_get_redis_like_value: error reading placeholder redis for key={key}", extra_data={'traceback': tb})
        return None


def _data_formatter(stored_obj: Any, requestFor: str, max_nodes: Optional[int], max_depth: Optional[int]):
    """Format a stored redis/cosmos object according to requestFor, max_nodes and max_depth.

    - requestFor == 'citating' -> return only the 'citatingPapers' portion
    - requestFor == 'references' -> return only the 'referedPapers' portion

    The function attempts to be tolerant: if the expected key is missing, it returns an empty list.
    max_nodes truncates lists; max_depth limits nested levels computed from the hierarchical
    structure (nesting depth). Items do not need a numeric 'depth' field — depth is
    determined by the JSON nesting of child lists.
    """
    if stored_obj is None:
        return {'result': [], 'count': 0}

    
    keys_to_try = LIST_KEYS.get('citating' if requestFor == 'citating' else 'references', [])
    key = None
    if isinstance(keys_to_try, list):
        for k in keys_to_try:
            
            if isinstance(stored_obj, dict) and k in stored_obj:
                key = k
                break
        
        if key is None:
            key = keys_to_try[0] if keys_to_try else None
    else:
        key = keys_to_try

    
    extracted = None
    if isinstance(stored_obj, dict):
        extracted = stored_obj.get(key)
        
    else:
        
        extracted = stored_obj

    if extracted is None:
        return {'result': [], 'count': 0}

    
    if isinstance(extracted, dict) and 'papers' in extracted:
        extracted = extracted['papers']

    
    if not isinstance(extracted, list):
        return {'result': extracted, 'count': 1}

    
    def _prune_item_children(item: Any, remaining_depth: int):
 
        if not isinstance(item, dict):
            return item

        if remaining_depth is None:
            
            return item

        
        if remaining_depth <= 1:
            
            for child_key in ('referencing', 'citedBy', 'citatingPapers', 'referredPapers'):
                if child_key in item:
                    item.pop(child_key, None)
            return item

        
        for child_key in ('referencing', 'citedBy', 'citatingPapers', 'referredPapers'):
            if child_key in item and isinstance(item[child_key], list):
                pruned_list = []
                for child in item[child_key]:
                    
                    child_copy = deepcopy(child)
                    pruned_child = _prune_item_children(child_copy, remaining_depth - 1)
                    pruned_list.append(pruned_child)
                item[child_key] = pruned_list

        return item

    try:
        
        if max_depth is not None:
            try:
                depth_val = int(max_depth)
            except Exception:
                depth_val = None
        else:
            depth_val = None

        
        if max_nodes is None or not (isinstance(max_nodes, int) and max_nodes > 0):
            if depth_val is not None:
                pruned = []
                for it in extracted:
                    it_copy = deepcopy(it)
                    pruned_item = _prune_item_children(it_copy, depth_val)
                    pruned.append(pruned_item)
            else:
                pruned = deepcopy(extracted)
            
            if isinstance(stored_obj, dict):
                parent_copy = deepcopy(stored_obj)
                if key is not None:
                    parent_copy[key] = pruned
                
                for child_key in ('referencing', 'citedBy', 'citatingPapers', 'referredPapers'):
                    try:
                        if key is None or child_key != key:
                            parent_copy.pop(child_key, None)
                    except Exception:
                        
                        pass
                return {'result': parent_copy, 'count': len(pruned)}
            return {'result': pruned, 'count': len(pruned)}

        
        
        
        
        
        
        

        def _score_of(obj: Any) -> float:
            try:
                s = obj.get('score') if isinstance(obj, dict) else None
                return float(s) if s is not None else 0.0
            except Exception:
                return 0.0

        
        child_keys = LIST_KEYS.get('citating' if requestFor == 'citating' else 'references', [])

        def _find_child_key(item: dict):
            if not isinstance(item, dict):
                return None
            for k in child_keys:
                if k in item and isinstance(item[k], list):
                    return k
            return None

        
        
        
        
        def _allocate_for_item(item: Any, remaining_depth: Optional[int], remaining_slots: int):
            if remaining_slots <= 0:
                return 0, None
            
            used = 1
            item_copy = deepcopy(item) if isinstance(item, dict) else deepcopy(item)

            
            
            if remaining_depth is not None and remaining_depth <= 1:
                if isinstance(item_copy, dict):
                    for ck in ('referencing', 'citedBy', 'citatingPapers', 'referredPapers'):
                        item_copy.pop(ck, None)
                return used, item_copy

            
            child_key = _find_child_key(item_copy) if isinstance(item_copy, dict) else None
            
            if not child_key or remaining_slots - used <= 0:
                
                
                if remaining_depth is not None and remaining_depth <= 1 and isinstance(item_copy, dict) and child_key:
                    item_copy.pop(child_key, None)
                return used, item_copy

            
            orig_children = item_copy.get(child_key, []) if isinstance(item_copy, dict) else []
            sorted_children = sorted(orig_children, key=_score_of, reverse=True)
            pruned_children = []

            
            next_depth = remaining_depth - 1 if remaining_depth is not None else None

            
            for child in sorted_children:
                if remaining_slots - used <= 0:
                    break
                
                child_used, pruned_child = _allocate_for_item(child, next_depth, remaining_slots - used)
                if child_used > 0 and pruned_child is not None:
                    pruned_children.append(pruned_child)
                    used += child_used

            
            if isinstance(item_copy, dict):
                if pruned_children:
                    item_copy[child_key] = pruned_children
                else:
                    
                    item_copy.pop(child_key, None)

            return used, item_copy

        
        roots_sorted = sorted(extracted, key=_score_of, reverse=True)
        remaining = max_nodes
        pruned = []
        total_used = 0
        for root in roots_sorted:
            if remaining <= 0:
                break
            
            used, pruned_root = _allocate_for_item(root, depth_val, remaining)
            if used > 0 and pruned_root is not None:
                pruned.append(pruned_root)
                remaining -= used
                total_used += used

        
        if isinstance(stored_obj, dict):
            parent_copy = deepcopy(stored_obj)
            if key is not None:
                parent_copy[key] = pruned
            
            for child_key in ('referencing', 'citedBy', 'citatingPapers', 'referredPapers'):
                try:
                    if key is None or child_key != key:
                        parent_copy.pop(child_key, None)
                except Exception:
                    pass
            return {'result': parent_copy, 'count': total_used}
        return {'result': pruned, 'count': total_used}
    except Exception:
        pruned = deepcopy(extracted)
        return {'result': pruned, 'count': len(pruned)}


def _has_computed_flag(stored_obj: Any, requestFor: str) -> bool:

    if not isinstance(stored_obj, dict):
        return False
    flag_key = COMPUTED_FLAGS.get('citating' if requestFor == 'citating' else 'references')
    val = stored_obj.get(flag_key)
    logger.debug(f"_has_computed_flag: checking flag_key={flag_key} value={val} for requestFor={requestFor}")
    if val is None:
        return False
    if isinstance(val, bool):
        return bool(val)
    try:
        return str(val).strip().upper() == 'Y'
    except Exception:
        return False


def _handle_get_papers(req: func.HttpRequest, requestFor: str) -> func.HttpResponse:

    try:
        body = {}
        try:
            body = req.get_json()
        except ValueError:
            
            body = {}

        
        try:
            raw_body = req.get_body().decode('utf-8', errors='ignore') if req.get_body() is not None else ''
        except Exception:
            raw_body = '<unable to read body>'

        doi_raw = body.get('doi') or req.params.get('doi')
        request_type = (body.get('requestType') or req.params.get('requestType') or '').lower()
        max_nodes = body.get('max_nodes') or req.params.get('max_nodes')
        max_depth = body.get('max_depth') or req.params.get('max_depth')

        logger.info(f"_handle_get_papers: incoming requestFor={requestFor} doi={doi_raw} requestType={request_type} max_nodes={max_nodes} max_depth={max_depth} body_len={len(raw_body)}")

        
        try:
            max_nodes = int(max_nodes) if max_nodes is not None and str(max_nodes) != '' else None
        except Exception:
            max_nodes = None
        try:
            max_depth = int(max_depth) if max_depth is not None and str(max_depth) != '' else None
        except Exception:
            max_depth = None

        if not doi_raw:
            logger.warning(f"Missing doi in request: requestFor={requestFor} requestType={request_type}")
            return func.HttpResponse(json.dumps({'statusMessage': 'ERROR', 'message': 'Missing doi in request'}), status_code=400, mimetype='application/json')
        if request_type not in ('new', 'follow'):
            logger.warning(f"Invalid requestType: {request_type} (expected 'new' or 'follow') for doi={doi_raw}")
            return func.HttpResponse(json.dumps({'statusMessage': 'ERROR', 'message': 'Invalid requestType; must be "new" or "follow"'}), status_code=400, mimetype='application/json')

        doi_id = _extract_doi_id(doi_raw)
        if not doi_id:
            return func.HttpResponse(json.dumps({'statusMessage': 'ERROR', 'message': 'Unable to parse DOI'}), status_code=400, mimetype='application/json')

        key = doi_id
        normalized_key = key.replace('/', '_')
        logger.info(f"_handle_get_papers: normalized_key={normalized_key} for doi_id={doi_id}")
        if request_type == 'new':
            
            redis_obj = _get_redis_like_value(normalized_key)
            if isinstance(redis_obj, dict):
                
                logger.info(f"Entering has_computed_flag check for redis_obj for key={normalized_key} requestFor={requestFor}")
                if isinstance(redis_obj, dict) and not _has_computed_flag(redis_obj, requestFor):
                    logger.info(f"redis object for {normalized_key} present but not computed for {requestFor}, continuing to cosmos")
                    redis_obj = None
            else:
                logger.info(f"redis miss for key={normalized_key} requestFor={requestFor}")

            if redis_obj is not None:
                formatted = _data_formatter(redis_obj, requestFor, max_nodes, max_depth)
                
                return func.HttpResponse(json.dumps({
                    'statusMessage': 'SUCCESS',
                    'message': 'Fetched Data',
                    'result': formatted['result'],
                    'count': formatted['count'],
                    'log': 'available in redis'
                }, default=str, ensure_ascii=False), status_code=200, mimetype='application/json')

            
            cosmos_obj = _cosmos.get_document(key)
            if cosmos_obj is not None:
                
                if isinstance(cosmos_obj, dict) and not _has_computed_flag(cosmos_obj, requestFor):
                    logger.info(f"cosmos object for {key} present but not computed for {requestFor}, triggering durable")
                    cosmos_obj = None

            if cosmos_obj is not None:
                
                _redis.set(key, cosmos_obj)
                formatted = _data_formatter(cosmos_obj, requestFor, max_nodes, max_depth)
                return func.HttpResponse(json.dumps({
                    'statusMessage': 'SUCCESS',
                    'message': 'Fetched Data',
                    'result': formatted['result'],
                    'count': formatted['count'],
                    'log': 'available in cosmos and updated redis'
                }, default=str, ensure_ascii=False), status_code=200, mimetype='application/json')

            
            triggered = _trigger_durable_for_doi(doi_id, requestFor=requestFor)
            log_msg = f'durable function triggered for {doi_id}' if triggered else f'durable trigger failed for {doi_id}'
            
            status_code = 202 if triggered else 500
            resp_payload = json.dumps({
                'statusMessage': 'SUCCESS',
                'message': 'processing',
                'result': 0,
                'log': log_msg
            }, ensure_ascii=False)
            logger.info(f"Durable trigger result for doi={doi_id} requestFor={requestFor} triggered={triggered} returning_status={status_code} payload_len={len(resp_payload)}")
            logger.debug(f"Response payload: {resp_payload}")
            return func.HttpResponse(resp_payload, status_code=status_code, mimetype='application/json')

        
        if request_type == 'follow':
            
            
            
            
            logger.info(f"follow request: doi_id={doi_id} normalized_key={normalized_key}")

            
            redis_obj = _get_redis_like_value(normalized_key)

            
            if redis_obj is None:
                try:
                    store_dict = getattr(_redis, 'store', {})
                    for candidate_key, candidate_val in store_dict.items():
                        if isinstance(candidate_val, dict) and candidate_val.get('id') == normalized_key:
                            redis_obj = candidate_val
                            logger.info(f"follow: found redis record by 'id' field at key={candidate_key}")
                            break
                except Exception:
                    import traceback as _tb
                    tb = _tb.format_exc()
                    logger.debug('follow: error scanning redis store for id-match', extra_data={'traceback': tb})

            
            if redis_obj is None:
                redis_obj = _get_redis_like_value(key)

            if redis_obj is None:
                return func.HttpResponse(json.dumps({
                    'statusMessage': 'SUCCESS',
                    'message': 'Fetched Data',
                    'result': 0,
                    'log': f'{normalized_key} in process'
                }, ensure_ascii=False), status_code=200, mimetype='application/json')

            
            
            if isinstance(redis_obj, (int, float)):
                return func.HttpResponse(json.dumps({
                    'statusMessage': 'SUCCESS',
                    'message': 'processing',
                    'result': redis_obj,
                    'log': f'progress update to {redis_obj}$'
                }, ensure_ascii=False), status_code=200, mimetype='application/json')

            if isinstance(redis_obj, str) and re.fullmatch(r'\d+(?:\.\d+)?', redis_obj.strip()):
                num = float(redis_obj) if '.' in redis_obj else int(redis_obj)
                return func.HttpResponse(json.dumps({
                    'statusMessage': 'SUCCESS',
                    'message': 'processing',
                    'result': num,
                    'log': f'progress update to {num}$'
                }, ensure_ascii=False), status_code=200, mimetype='application/json')

            
            formatted = _data_formatter(redis_obj, requestFor, max_nodes, max_depth)
            return func.HttpResponse(json.dumps({
                'statusMessage': 'SUCCESS',
                'message': 'Fetched Data',
                'result': formatted['result'],
                'count': formatted['count'],
                'log': f'{key} computed and stored in redis'
            }, default=str, ensure_ascii=False), status_code=200, mimetype='application/json')

    except Exception:
        
        tb = traceback.format_exc()
        try:
            req_body_preview = req.get_body().decode('utf-8', errors='ignore')[:2000]
        except Exception:
            req_body_preview = '<unavailable>'
        logger.error(f'getPapers failed for requestFor={requestFor} doi={doi_raw} requestType={request_type} body_preview={req_body_preview} \n{tb}')
        return func.HttpResponse(json.dumps({'statusMessage': 'ERROR', 'message': 'Internal server error', 'detail': str(tb).splitlines()[-1] if tb else ''}), status_code=500, mimetype='application/json')


def getReferences(req: func.HttpRequest) -> func.HttpResponse:
    """HTTP endpoint: getReferences -> requestFor='references'"""
    return _handle_get_papers(req, requestFor='references')


def getCitating(req: func.HttpRequest) -> func.HttpResponse:
    """HTTP endpoint: getCitating -> requestFor='citating'"""
    return _handle_get_papers(req, requestFor='citating')
