import json
import traceback
from typing import Dict, List, Any
import azure.functions as func
from utils.logger import get_logger

logger = get_logger('CommunityDetection')


def _to_float_list(vec_raw: Any) -> List[float]:
    if not isinstance(vec_raw, list):
        return []
    out = []
    for v in vec_raw:
        try:
            out.append(float(v))
        except Exception:
            try:
                out.append(float(str(v).strip()))
            except Exception:
                continue
    return out


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    norma = 0.0
    normb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        norma += x * x
        normb += y * y
    if norma <= 0 or normb <= 0:
        return 0.0
    try:
        return dot / ((norma ** 0.5) * (normb ** 0.5))
    except Exception:
        return 0.0


class UnionFind:
    def __init__(self):
        self.parent = {}

    def find(self, x):
        if x not in self.parent:
            self.parent[x] = x
            return x
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra = self.find(a)
        rb = self.find(b)
        if ra == rb:
            return
        self.parent[rb] = ra


def detectCommunities(req: func.HttpRequest) -> func.HttpResponse:
    """HTTP handler for /detectCommunities

    Expects JSON body: { id: [v1,...,v16], ... }
    Optional JSON key: 'threshold' float between -1 and 1 (default 0.9)

    Returns JSON: { statusMessage, message, result: { id: community_id }, communityCount }
    """
    try:
        body = {}
        try:
            body = req.get_json()
        except Exception:
            body = {}

        if not isinstance(body, dict) or not body:
            return func.HttpResponse(json.dumps({'statusMessage': 'ERROR', 'message': 'Missing or invalid JSON body. Expect dict of id->vector.'}), status_code=400, mimetype='application/json')


        threshold = body.get('threshold') if 'threshold' in body else None
        try:
            threshold = float(threshold) if threshold is not None else 0.9
        except Exception:
            threshold = 0.9


        vectors: Dict[str, List[float]] = {}
        for k, v in body.items():
            if k == 'threshold':
                continue
            fl = _to_float_list(v)
            if not fl:
                continue
            vectors[str(k)] = fl

        if not vectors:
            return func.HttpResponse(json.dumps({'statusMessage': 'ERROR', 'message': 'No valid vectors found in body.'}), status_code=400, mimetype='application/json')

        dims = {len(v) for v in vectors.values()}
        if len(dims) != 1:
            logger.warning(f'Inconsistent vector lengths found: {dims}')


        ids = list(vectors.keys())
        uf = UnionFind()

        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                id_i = ids[i]
                id_j = ids[j]
                vi = vectors.get(id_i)
                vj = vectors.get(id_j)
                if not vi or not vj or len(vi) != len(vj):
                    continue
                sim = _cosine_similarity(vi, vj)
                if sim >= threshold:
                    uf.union(id_i, id_j)

        groups = {}
        for _id in ids:
            root = uf.find(_id)
            groups.setdefault(root, []).append(_id)

        result = {}
        community_list = list(groups.values())
        for idx, grp in enumerate(community_list):
            for member in grp:
                result[member] = idx

        community_count = len(community_list)

        return func.HttpResponse(json.dumps({'statusMessage': 'SUCCESS', 'message': 'Communities detected', 'result': result, 'communityCount': community_count}, ensure_ascii=False), status_code=200, mimetype='application/json')

    except Exception:
        tb = traceback.format_exc()
        logger.error(f'detectCommunities failed\n{tb}')
        return func.HttpResponse(json.dumps({'statusMessage': 'ERROR', 'message': 'Internal server error'}), status_code=500, mimetype='application/json')
