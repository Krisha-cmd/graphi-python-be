"""
SearchFunctions module
Implements search endpoints using OpenAlex.
"""
import json
import requests
from urllib.parse import quote
import azure.functions as func
from utils.logger import get_logger


from modules.cite_functions.functions import _extract_doi

logger = get_logger('SearchFunctions')

_OPENALEX_BASE = "https://api.openalex.org"


def _map_work_for_search_local(work: dict) -> dict:
    """Map an OpenAlex work to a compact item (title, doi url, authors[], venue, year)."""
    if not work or not isinstance(work, dict):
        return {"title": "", "doi": "", "authors": [], "venue": "", "year": None}

    title = work.get('title') or work.get('display_name') or ""

    doi_val = work.get('doi_url') or (work.get('ids') or {}).get('doi') or work.get('doi') or ""
    if doi_val and not str(doi_val).startswith('http'):
        doi_val = f"https://doi.org/{doi_val}"

    authors = []
    for a in (work.get('authorships') or [])[:20]:
        author_obj = a.get('author') or {}
        name = author_obj.get('display_name')
        if name:
            authors.append(name)

    venue = (work.get('host_venue') or {}).get('display_name') or ""
    year = work.get('publication_year') or None
    try:
        year = int(year) if year is not None else None
    except Exception:
        year = None

    return {
        "title": title,
        "doi": doi_val or "",
        "authors": authors,
        "venue": venue,
        "year": year,
    }


def search_openalex_list(req: func.HttpRequest) -> func.HttpResponse:

    try:
        query = None
        try:
            if getattr(req, 'headers', None):
                query = req.headers.get('x-search-query')
        except Exception:
            query = None

        if not query or not isinstance(query, str) or not query.strip():
            return func.HttpResponse(json.dumps({'error': 'x-search-query header is required'}), status_code=400, mimetype='application/json')

        query = query.strip()
        limit = 10

        
        doi = None
        doi_candidate = _extract_doi(query)
        if doi_candidate and doi_candidate.lower().startswith('10.'):
            doi = doi_candidate

        
        works = []
        try:
            if doi:
                encoded = quote(doi, safe='')
                url = f"{_OPENALEX_BASE}/works/https://doi.org/{encoded}"
                r = requests.get(url, timeout=10)
                if r.status_code == 200:
                    j = r.json()
                    if isinstance(j, dict):
                        works = [j]
            else:
                url = f"{_OPENALEX_BASE}/works"
                r = requests.get(url, params={"search": query, "per-page": limit}, timeout=10)
                if r.status_code == 200:
                    j = r.json()
                    if isinstance(j, dict):
                        works = j.get("results", []) or []
        except Exception:
            
            works = []

        
        items = []
        seen = set()
        for w in works or []:
            try:
                item = _map_work_for_search_local(w)
            except Exception:
                continue
            key = (item.get('doi') or '').strip().lower() or (item.get('title') or '').strip().lower()
            if not key or key in seen:
                continue
            seen.add(key)
            items.append(item)
            if len(items) >= limit:
                break

        
        resp = {
            "query": query,
            "results": items,
            "statusMessage": "SUCCESS" if items else "FAILURE",
            "message": f"{len(items)} results found" if items else "no results found"
        }

        return func.HttpResponse(json.dumps(resp, ensure_ascii=False), status_code=200, mimetype='application/json')

    except Exception as e:
        import traceback as _tb
        tb = _tb.format_exc()
        logger.error(f'search_openalex_list failed\n{tb}')
        return func.HttpResponse(json.dumps({'error': 'Internal server error'}), status_code=500, mimetype='application/json')
