
import os
import json
import requests
import traceback
from typing import Any, List, Optional
import azure.functions as func
from utils.logger import get_logger
from copy import deepcopy

logger = get_logger('RelevantFunctions')

_LOCAL_CONFIG = {}
_CONFIG_PATH = os.path.join(os.path.dirname(__file__), 'config.json')
try:
    if os.path.exists(_CONFIG_PATH):
        with open(_CONFIG_PATH, 'r', encoding='utf-8') as _f:
            _LOCAL_CONFIG = json.load(_f)
except Exception:
    _LOCAL_CONFIG = {}


def _extract_doi_id(doi_input: str) -> str:
    if not doi_input:
        return ''
    s = doi_input.strip()
    
    if 'doi.org/' in s:
        try:
            return s.split('doi.org/')[1].strip()
        except Exception:
            return s
    s = s.replace('doi:', '').strip()
    s = s.replace('https://', '').replace('http://', '')
    return s


def _fetch_metadata_crossref(doi_id: str) -> dict:
    out = {
        'id': doi_id,
        'doi': doi_id,
        'title': '',
        'authors': [],
        'year': None,
        'keywords': [],
        'venue': '',
        'abstract': '',
        'citations': 0,
        'references': 0
    }
    try:
        url = f'https://api.crossref.org/works/{requests.utils.requote_uri(doi_id)}'
        resp = requests.get(url, timeout=8)
        if resp.status_code != 200:
            logger.info(f'Crossref metadata fetch failed status={resp.status_code} for doi={doi_id}')
            return out
        data = resp.json().get('message', {})
        out['title'] = data.get('title', [''])[0] if isinstance(data.get('title'), list) else data.get('title', '')
        authors = []
        for a in data.get('author', []) or []:
            name = ''
            if 'family' in a and 'given' in a:
                name = f"{a.get('given','').strip()} {a.get('family','').strip()}".strip()
            else:
                name = a.get('name') or ''
            if name:
                authors.append(name)
        out['authors'] = authors
        out['year'] = (data.get('published-print') or data.get('published-online') or {}).get('date-parts', [[None]])[0][0]
        out['keywords'] = data.get('subject', []) or []
        out['venue'] = data.get('container-title', [''])[0] if isinstance(data.get('container-title'), list) else data.get('container-title','')
        out['abstract'] = data.get('abstract','') or ''
       
        return out
    except Exception:
        tb = traceback.format_exc()
        logger.error(f'_fetch_metadata_crossref error for {doi_id}\n{tb}')
        return out


def _fetch_metadata_openalex(doi_id: str) -> dict:

    out = {
        'id': doi_id,
        'doi': doi_id,
        'title': '',
        'authors': [],
        'year': None,
        'venue': '',
        'abstract': '',
        'keywords': [],
        'citations': 0,
        'references': 0,
    }

    try:
        doi_clean = doi_id.strip()
        if doi_clean.lower().startswith("https://doi.org/"):
            doi_clean = doi_clean.replace("https://doi.org/", "")
        elif doi_clean.lower().startswith("doi:"):
            doi_clean = doi_clean.replace("doi:", "").strip()

        encoded = requests.utils.requote_uri(doi_clean)
        url = f"https://api.openalex.org/works/https://doi.org/{encoded}"

        r = requests.get(url, timeout=10)
        if r.status_code != 200:
            logger.warning(f"OpenAlex fetch failed [{r.status_code}] for DOI={doi_id}")
            return out

        j = r.json()
        if not isinstance(j, dict):
            logger.warning(f"Unexpected OpenAlex response format for DOI={doi_id}")
            return out


        out['openalex_id'] = j.get('id', '')
        out['title'] = j.get('title') or j.get('display_name') or ''
        out['venue'] = (j.get('host_venue') or {}).get('display_name') or ''
        out['publication_date'] = j.get('publication_date') or ''


        authors, institutions = [], []
        for a in (j.get('authorships') or []):
            author_obj = a.get('author') or {}
            name = author_obj.get('display_name') or author_obj.get('name')
            if name:
                authors.append(name)

            insts = a.get('institutions') or []
            for inst in insts:
                inst_name = inst.get('display_name') or inst.get('name')
                if inst_name:
                    institutions.append(inst_name)

        out['authors'] = authors[:25]

        year = j.get('publication_year')
        try:
            out['year'] = int(year) if year else None
        except Exception:
            out['year'] = None

        
        
        
        ai = j.get('abstract_inverted_index')
        if ai:
            out['abstract'] = _convert_inverted_index_to_text(ai)
        else:
            out['abstract'] = j.get('abstract') or ''

        
        
        
        kw = []
        for c in (j.get('concepts') or []):
            name = c.get('display_name')
            if name:
                kw.append(name)
        out['keywords'] = kw[:20]
        

        
        
        
        cit_candidates = [
            j.get('cited_by_count'),
            j.get('cited_by'),
            j.get('citation_count'),
            j.get('citations')
        ]
        for c in cit_candidates:
            try:
                if c is not None:
                    out['citations'] = int(c)
                    break
            except Exception:
                continue

        
        
        
        refs = j.get('referenced_works') or j.get('references') or j.get('reference_count')
        if isinstance(refs, list):
            out['references'] = len(refs)
        else:
            try:
                out['references'] = int(refs) if refs is not None else 0
            except Exception:
                out['references'] = 0

        return out

    except Exception as e:
        tb = traceback.format_exc()
        logger.error(f'_fetch_metadata_openalex error for {doi_id}: {e}\n{tb}')
        return out



def _convert_inverted_index_to_text(inv: Any) -> str:
    if not isinstance(inv, dict):
        return inv if isinstance(inv, str) else ''
    
    pos_map = {}
    max_pos = -1
    for word, positions in inv.items():
        if not isinstance(positions, list):
            continue
        for p in positions:
            try:
                p_int = int(p)
            except Exception:
                continue
            pos_map[p_int] = word
            if p_int > max_pos:
                max_pos = p_int
    if max_pos < 0:
        return ''
    parts = []
    for i in range(0, max_pos + 1):
        parts.append(pos_map.get(i, ''))
    
    return ' '.join([p for p in parts if p]).strip()


def _normalize_metadata_fields(fields: Any) -> dict:

    if not isinstance(fields, dict):
        return {}
    out = {}
    
    out['title'] = fields.get('title') or fields.get('display_name') or ''
    
    authors = fields.get('authors') or fields.get('author') or []
    if isinstance(authors, list):
        out['authors'] = authors
    elif isinstance(authors, dict):
        
        out['authors'] = [v for v in authors.values() if isinstance(v, str)]
    else:
        out['authors'] = []
    
    abstract = fields.get('abstract') or fields.get('abstract_inverted_index') or ''
    if isinstance(abstract, dict):
        out['abstract'] = _convert_inverted_index_to_text(abstract)
    elif isinstance(abstract, list):
        
        out['abstract'] = ' '.join([str(a) for a in abstract])
    else:
        out['abstract'] = abstract or ''
    
    out['keywords'] = fields.get('keywords') or fields.get('subject') or []
    if not isinstance(out['keywords'], list):
        out['keywords'] = [out['keywords']] if out['keywords'] else []
    
    
    cit = None
    for key in ('citations', 'cited_by_count', 'cited_by', 'citation_count', 'citationCount'):
        if key in fields and fields.get(key) is not None:
            cit = fields.get(key)
            break
    try:
        out['citations'] = int(cit) if cit is not None else 0
    except Exception:
        try:
            out['citations'] = int(str(cit))
        except Exception:
            out['citations'] = 0
    
    
    refs = None
    for key in ('references', 'referenced_works', 'reference_count', 'references_count'):
        if key in fields and fields.get(key) is not None:
            refs = fields.get(key)
            break
    if isinstance(refs, list):
        
        if len(refs) == 0:
            out['references'] = 0
        else:
            first = refs[0]
            try:
                out['references'] = int(first)
            except Exception:
                out['references'] = len(refs)
    else:
        try:
            out['references'] = int(refs) if refs is not None else 0
        except Exception:
            out['references'] = 0
    
    out['venue'] = fields.get('venue') or fields.get('container-title') or ''
    return out


def _query_pinecone_rest_by_text(title: str, top_k: int):
    """Query Pinecone via REST search endpoint using text. Reads configuration from
    modules/relevant_functions/config.json (key: pinecone_rest) or environment variables.

    Expected config keys under 'pinecone_rest':
      - url: Base URL for Pinecone REST (e.g. https://...pinecone.io)
      - api_key: API key to send in 'Api-Key' header
      - namespace: namespace to search (default: 'my-namespace')
      - api_version: X-Pinecone-API-Version header (default: '2025-01')

    Returns a list of match dicts (may be empty). Raises RuntimeError on failure.
    """
    
    cfg = _LOCAL_CONFIG.get('pinecone_rest', {}) if isinstance(_LOCAL_CONFIG, dict) else {}
    base_url = os.environ.get('PINECONE_REST_URL') or cfg.get('url') or ''
    api_key = os.environ.get('PINECONE_API_KEY') or cfg.get('api_key') or ''
    namespace = os.environ.get('PINECONE_NAMESPACE') or cfg.get('namespace') or 'my-namespace'
    api_version = os.environ.get('PINECONE_API_VERSION') or cfg.get('api_version') or '2025-01'

    if not base_url or not api_key:
        raise RuntimeError('Pinecone REST URL or API key missing. Configure modules/relevant_functions/config.json with pinecone_rest.url and pinecone_rest.api_key or set PINECONE_REST_URL/PINECONE_API_KEY env vars')

    search_url = f"{base_url.rstrip('/')}/records/namespaces/{namespace}/search"

    headers = {
        'Accept': 'application/json',
        'Content-Type': 'application/json',
        'Api-Key': api_key,
        'X-Pinecone-API-Version': api_version,
    }

    payload = {
        'query': {
            'inputs': {'text': title},
            'top_k': int(top_k)
        }
    }

    try:
        r = requests.post(search_url, headers=headers, json=payload, timeout=12)
    except Exception as e:
        tb = traceback.format_exc()
        logger.error(f'pinecone REST request failed: {e}\n{tb}')
        raise RuntimeError(f'Pinecone REST request failed: {e}')

    if r.status_code != 200:
        tb = ''
        try:
            tb = r.text
        except Exception:
            tb = ''
        logger.error(f'pinecone REST search returned status {r.status_code}: {tb}')
        raise RuntimeError(f'Pinecone REST search failed with status {r.status_code}')

    try:
        j = r.json()
    except Exception:
        logger.error('pinecone REST returned non-json response')
        raise RuntimeError('Pinecone REST returned non-json response')

    
    if isinstance(j, dict):
        
        if 'matches' in j and isinstance(j['matches'], list):
            return j.get('matches', [])

        
        if 'result' in j and isinstance(j['result'], dict):
            hits = j['result'].get('hits') or j['result'].get('matches')
            if isinstance(hits, list):
                out = []
                for h in hits:
                    try:
                        hid = h.get('_id') or h.get('id') or h.get('_rid')
                        hscore = h.get('_score') or h.get('score') or None
                        
                        out.append({'id': hid, 'score': hscore})
                    except Exception:
                        continue
                return out

        
        if 'results' in j and isinstance(j.get('results'), list) and j['results']:
            first = j['results'][0]
            if isinstance(first, dict) and 'matches' in first and isinstance(first['matches'], list):
                return first.get('matches', [])

    
    def _find_hits(obj):
        if isinstance(obj, dict):
            if 'hits' in obj and isinstance(obj['hits'], list):
                return obj['hits']
            for v in obj.values():
                res = _find_hits(v)
                if res:
                    return res
        elif isinstance(obj, list):
            for item in obj:
                res = _find_hits(item)
                if res:
                    return res
        return []

    hits = _find_hits(j)
    out = []
    for h in hits:
        try:
            hid = h.get('_id') or h.get('id') or h.get('_rid')
            hscore = h.get('_score') or h.get('score') or None
            out.append({'id': hid, 'score': hscore})
        except Exception:
            continue
    return out


def getVectorById(ids: List[str], namespace: Optional[str] = None, base_url: Optional[str] = None, api_key: Optional[str] = None, api_version: Optional[str] = None) -> dict:

    
    cfg = _LOCAL_CONFIG.get('pinecone_rest', {}) if isinstance(_LOCAL_CONFIG, dict) else {}
    base_url = base_url or os.environ.get('PINECONE_REST_URL') or cfg.get('url') or ''
    api_key = api_key or os.environ.get('PINECONE_API_KEY') or cfg.get('api_key') or ''
    namespace = namespace or os.environ.get('PINECONE_NAMESPACE') or cfg.get('namespace') or 'my-namespace'
    api_version = api_version or os.environ.get('PINECONE_API_VERSION') or cfg.get('api_version') or '2024-07'

    if not base_url or not api_key:
        raise RuntimeError('Pinecone REST URL or API key missing. Set PINECONE_REST_URL/PINECONE_API_KEY or configure modules/relevant_functions/config.json')

    fetch_url = f"{base_url.rstrip('/')}/vectors/fetch"

    headers = {
        'Accept': 'application/json',
        'Api-Key': api_key,
        'X-Pinecone-API-Version': api_version,
    }

    
    params = []
    if not ids:
        return {}
    for _id in ids:
        if _id is None:
            continue
        params.append(('ids', _id))
    
    if namespace:
        params.append(('namespace', namespace))

    try:
        r = requests.get(fetch_url, headers=headers, params=params, timeout=12)
    except Exception as e:
        tb = traceback.format_exc()
        logger.error(f'pinecone REST vectors/fetch request failed: {e}\n{tb}')
        raise RuntimeError(f'Pinecone REST vectors/fetch request failed: {e}')

    if r.status_code != 200:
        tb_text = ''
        try:
            tb_text = r.text
        except Exception:
            tb_text = ''
        logger.error(f'pinecone REST vectors/fetch returned status {r.status_code}: {tb_text}')
        raise RuntimeError(f'Pinecone REST vectors/fetch failed with status {r.status_code}')

    try:
        j = r.json()
    except Exception:
        logger.error('pinecone REST vectors/fetch returned non-json response')
        raise RuntimeError('Pinecone REST vectors/fetch returned non-json response')

    
    if isinstance(j, dict):
        if 'vectors' in j and isinstance(j['vectors'], dict):
            return j['vectors']
        
        if 'result' in j and isinstance(j['result'], dict) and 'vectors' in j['result'] and isinstance(j['result']['vectors'], dict):
            return j['result']['vectors']
        
        all_vals = True
        for v in j.values():
            if not (isinstance(v, dict) and 'values' in v):
                all_vals = False
                break
        if all_vals:
            return j

    
    return {}


def mapVectorsToReferred(referred: List[dict], vectors: dict, top_n: int = 16) -> List[dict]:

    if not isinstance(referred, list):
        return referred

    for item in referred:
        item_id = item.get('id') or item.get('doi') or ''
        if not item_id:
            item['vector'] = None
            continue

        
        candidates = [item_id, item_id.replace('/', '_'), item_id.replace('_', '/')]
        vec_obj = None
        for k in candidates:
            if k in vectors:
                vec_obj = vectors.get(k)
                break

        if not vec_obj:
            
            
            item['vector'] = None
            continue

        
        vals = None
        if isinstance(vec_obj, dict) and 'values' in vec_obj:
            vals = vec_obj.get('values')
        elif isinstance(vec_obj, list):
            vals = vec_obj
        else:
            vals = None

        if isinstance(vals, list) and len(vals) > 0:
            try:
                item['vector'] = vals[:int(top_n)]
            except Exception:
                item['vector'] = vals[:16]
        else:
            item['vector'] = None

    return referred


def getRelevantWorks(req: func.HttpRequest) -> func.HttpResponse:
    try:
        body = {}
        try:
            body = req.get_json()
        except Exception:
            body = {}

        doi_raw = body.get('doi') or req.params.get('doi')
        max_nodes = body.get('max_nodes') or req.params.get('max_nodes') or 10
        try:
            max_nodes = int(max_nodes)
        except Exception:
            max_nodes = 10

        if not doi_raw:
            return func.HttpResponse(json.dumps({'statusMessage':'ERROR','message':'Missing doi'}), status_code=400, mimetype='application/json')

        doi_id = _extract_doi_id(doi_raw)
        if not doi_id:
            return func.HttpResponse(json.dumps({'statusMessage':'ERROR','message':'Unable to parse DOI'}), status_code=400, mimetype='application/json')

        
        meta = _fetch_metadata_openalex(doi_id)

        
        
        top_k = min(int(max_nodes), 16) if max_nodes and int(max_nodes) > 0 else 16
        title = (meta.get('title') or '').strip()
        if not title:
            return func.HttpResponse(json.dumps({'statusMessage':'ERROR','message':'Could not extract a title from OpenAlex metadata to perform a text query.'}), status_code=422, mimetype='application/json')

        try:
            matches = _query_pinecone_rest_by_text(title, top_k)
        except RuntimeError as e:
            return func.HttpResponse(json.dumps({'statusMessage':'ERROR','message':str(e)}), status_code=502, mimetype='application/json')
        except Exception as e:
            return func.HttpResponse(json.dumps({'statusMessage':'ERROR','message':f'Pinecone REST text query failed: {str(e)}'}), status_code=500, mimetype='application/json')

        
        referred = []
        ids=[]
        for m in matches:
            
            mid = m.get('id') if isinstance(m, dict) else getattr(m, 'id', None)
            ids.append(mid)
            score = m.get('score') if isinstance(m, dict) else getattr(m, 'score', None)
            mid = mid.replace('_', '/')
            
            hit_meta = _fetch_metadata_openalex(mid) if mid else {}

            item = {
                'doi': f'https://doi.org/{mid}' if mid else None,
                'id': mid,
                'title': hit_meta.get('title') or '',
                'authors': hit_meta.get('authors') or [],
                'venue': hit_meta.get('venue') or '',
                'keywords': hit_meta.get('keywords') or [],
                'abstract': hit_meta.get('abstract') or '',
                'vector': None,
                'score': score,
                'citations': hit_meta.get('citations', 0),
                'references': hit_meta.get('references', 0),
            }
            referred.append(item)
        
        vectors = getVectorById(ids)
        referred = mapVectorsToReferred(referred, vectors)
        parent = deepcopy(meta)
        parent['vector']=getVectorById([doi_id.replace('/', '_')]).get(doi_id.replace('/', '_'), {}).get('values', None)
        parent['relatedPapers'] = referred

        
        try:
            parent_vec_id = doi_id.replace('/', '_')
            pvecs = getVectorById([parent_vec_id])
            pvec_obj = pvecs.get(parent_vec_id) if isinstance(pvecs, dict) else None
            if pvec_obj and isinstance(pvec_obj, dict) and 'values' in pvec_obj and isinstance(pvec_obj['values'], list):
                parent['vector'] = pvec_obj['values'][:16]
            else:
                parent['vector'] = None
        except Exception as e:
            logger.warning(f'parent vector fetch failed: {e}')
            parent['vector'] = None

        return func.HttpResponse(json.dumps({'statusMessage':'SUCCESS','message':'Fetched Data','result': parent,'count': len(referred),'log': f'{doi_id} relevant works fetched from pinecone'}, default=str, ensure_ascii=False), status_code=200, mimetype='application/json')

    except Exception:
        tb = traceback.format_exc()
        logger.error(f'getRelevantWorks failed\n{tb}')
        return func.HttpResponse(json.dumps({'statusMessage':'ERROR','message':'Internal server error'}), status_code=500, mimetype='application/json')
