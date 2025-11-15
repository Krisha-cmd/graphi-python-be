
import json
import re
import requests
import azure.functions as func
from urllib.parse import quote
from datetime import datetime
import xml.etree.ElementTree as ET
from utils.logger import get_logger


logger = get_logger('CiteFunctions')


def _extract_doi(doi_input: str) -> str:
	if not doi_input:
		return ""
	doi_input = doi_input.strip()
	if "doi.org/" in doi_input:
		return doi_input.split('doi.org/')[-1].strip()
	doi_input = re.sub(r'^https?://', '', doi_input)
	doi_input = re.sub(r'^doi:\s*', '', doi_input, flags=re.I)
	return doi_input


def _normalize_title(title: str) -> str:
	if not title:
		return title
	return title.title()


def _normalize_name(name: str) -> str:
	if not name:
		return name
	return name.title()


def _map_document_type_openalex(work: dict) -> str:
	t = work.get('type') or work.get('work_type') or ''
	t = t.lower()
	if 'preprint' in t or 'posted' in t:
		return 'preprint'
	if 'book' in t:
		return 'book'
	if 'thesis' in t or 'dissertation' in t:
		return 'thesis'
	if 'dataset' in t:
		return 'dataset'
	if 'journal' in t or 'article' in t or 'proceedings' in t:
		return 'article'
	return 'article'


def _build_response_from_openalex(work: dict) -> dict:
	title = _normalize_title(work.get('title') or work.get('display_name'))

	authors = []
	for a in work.get('authorships', []):
		author_obj = a.get('author') or {}
		name = _normalize_name(author_obj.get('display_name') or '')
		orcid = author_obj.get('orcid')
		authors.append({'name': name, 'orcid': orcid})

	venue = (work.get('host_venue') or {}).get('display_name')
	publication_date = work.get('publication_date')

	doc_type = _map_document_type_openalex(work)

	cited_by = work.get('cited_by_count')
	ref_count = work.get('referenced_works_count') or len(work.get('referenced_works', [])) if work.get('referenced_works') is not None else None

	keywords = [c.get('display_name') for c in work.get('concepts', []) if c.get('display_name')]

	abstract = work.get('abstract')

	return {
		'title': title,
		'authors': authors,
		'venue': venue,
		'publication_date': publication_date,
		'document_type': doc_type,
		'citation_count_cited_by': cited_by,
		'citation_count_references': ref_count,
		'keywords': keywords,
		'abstract': abstract,
		'source': 'openalex',
	}


def _build_response_from_semanticscholar(data: dict) -> dict:
	title = _normalize_title(data.get('title'))

	authors = []
	for a in data.get('authors', []):
		name = _normalize_name(a.get('name') or '')
		orcid = None
		if a.get('authorId'):
			pass
		authors.append({'name': name, 'orcid': orcid})

	venue = data.get('venue')
	publication_date = str(data.get('year')) if data.get('year') else None

	doc_type = 'article'

	cited_by = data.get('citationCount')
	ref_count = data.get('referenceCount')

	keywords = data.get('fieldsOfStudy') or []
	abstract = data.get('abstract')

	return {
		'title': title,
		'authors': authors,
		'venue': venue,
		'publication_date': publication_date,
		'document_type': doc_type,
		'citation_count_cited_by': cited_by,
		'citation_count_references': ref_count,
		'keywords': keywords,
		'abstract': abstract,
		'source': 'semanticscholar',
	}


def _extract_arxiv_id(text: str) -> str:
	if not text:
		return ''
	text = text.strip()
	m = re.search(r'arxiv\.org/(abs|pdf)/([^\s/]+)', text, flags=re.I)
	if m:
		return m.group(2)
	m = re.search(r'arXiv\.(\d{4}\.\d{4,5})', text, flags=re.I)
	if m:
		return m.group(1)
	m = re.search(r'(?:(?:arxiv)[:/])?(\d{4}\.\d{4,5}|[a-z\-]+/\d{7})', text, flags=re.I)
	if m:
		return m.group(1)
	return ''


def _build_response_from_arxiv(entry: ET.Element) -> dict:
	title = entry.findtext('title')
	title = _normalize_title(title)

	authors = []
	for a in entry.findall('author'):
		name = a.findtext('name')
		authors.append({'name': _normalize_name(name), 'orcid': None})

	venue = 'arXiv'
	publication_date = entry.findtext('published')

	doc_type = 'preprint'

	cited_by = None
	ref_count = None


	keywords = []
	for c in entry.findall('category'):
		term = c.attrib.get('term')
		if term:
			keywords.append(term)

	abstract = entry.findtext('summary')

	return {
		'title': title,
		'authors': authors,
		'venue': venue,
		'publication_date': publication_date,
		'document_type': doc_type,
		'citation_count_cited_by': cited_by,
		'citation_count_references': ref_count,
		'keywords': keywords,
		'abstract': abstract,
		'source': 'arxiv',
	}


def _query_arxiv(raw_input: str):

	arxiv_id = _extract_arxiv_id(raw_input)
	if not arxiv_id:
		return None, None, None
	url = f"http://export.arxiv.org/api/query?id_list={quote(arxiv_id)}"
	try:
		resp = requests.get(url, timeout=10, headers={'User-Agent': 'graphi-python-be/1.0'})
		if resp.status_code != 200:
			logger.info(f'arXiv lookup returned status {resp.status_code} for id {arxiv_id}')
			return None, resp.status_code, url
		root = ET.fromstring(resp.text)
		entry = root.find('{http://www.w3.org/2005/Atom}entry') or root.find('entry')
		if entry is None:
			return None, 200, url
		result = _build_response_from_arxiv(entry)
		return result, 200, url
	except Exception as e:
		logger.error('arXiv query failed', exception=e)
		return None, None, url


def _openalex_get_doi_from_openalex_id(openalex_id: str):
	if not openalex_id:
		return None
	try:
		w = openalex_id.split('/')[-1]
		api_url = f"https://api.openalex.org/works/{w}"
		resp = requests.get(api_url, timeout=10)
		if resp.status_code == 200:
			j = resp.json()
			doi = (j.get('ids') or {}).get('doi') or j.get('doi')
			return doi
	except Exception as e:
		logger.error('openalex get doi failed', exception=e)
	return None


def _openalex_collect_referenced_dois(work_json: dict, max_items: int = 200) -> set:
	dois = set()
	refs = work_json.get('referenced_works') or []
	count = 0
	for ref in refs:
		if count >= max_items:
			break
		if not isinstance(ref, str):
			continue
		if 'doi.org/' in ref.lower():
			doi = _extract_doi(ref)
			if doi:
				dois.add(doi.lower())
				count += 1
				continue
		doi = _openalex_get_doi_from_openalex_id(ref)
		if doi:
			dois.add(doi.lower())
		count += 1
	return dois


def _openalex_collect_citing_dois(openalex_id: str, max_items: int = 200) -> set:
	dois = set()
	if not openalex_id:
		return dois
	w = openalex_id.split('/')[-1]
	url = f"https://api.openalex.org/works?filter=referenced_works:{w}&per-page={max_items}"
	try:
		resp = requests.get(url, timeout=15)
		if resp.status_code != 200:
			logger.info(f'OpenAlex cited-by lookup returned {resp.status_code} for {w}')
			return dois
		j = resp.json()
		results = j.get('results') or []
		for r in results:
			doi = (r.get('ids') or {}).get('doi') or r.get('doi')
			if doi:
				dois.add(doi.lower())
	except Exception as e:
		logger.error('openalex collect citing dois failed', exception=e)
	return dois


def _semanticscholar_collect_references(ss_json: dict) -> set:
	dois = set()
	if not ss_json:
		return dois
	refs = ss_json.get('references') or []
	for r in refs:
		ext = r.get('externalIds') or {}
		doi = None
		if isinstance(ext, dict):
			doi = ext.get('DOI') or ext.get('doi')
		if not doi:
			doi = r.get('doi')
		if doi and isinstance(doi, str) and doi.lower().startswith('10.'):
			dois.add(doi.lower())
	return dois


def _semanticscholar_collect_citations(ss_json: dict) -> set:
	dois = set()
	if not ss_json:
		return dois
	cits = ss_json.get('citations') or []
	for c in cits:
		ext = c.get('externalIds') or {}
		doi = None
		if isinstance(ext, dict):
			doi = ext.get('DOI') or ext.get('doi')
		if not doi:
			doi = c.get('doi')
		if doi and isinstance(doi, str) and doi.lower().startswith('10.'):
			dois.add(doi.lower())
	return dois


def _query_openalex(doi: str):
	encoded = quote(doi, safe='')
	primary_url = f"https://api.openalex.org/works/https://doi.org/{encoded}"
	try:
		resp = requests.get(primary_url, timeout=10)
		if resp.status_code == 200:
			return resp.json(), resp.status_code, primary_url
		if resp.status_code == 404:
			search_url = f"https://api.openalex.org/works?filter=doi:{quote(doi)}"
			s = requests.get(search_url, timeout=10)
			if s.status_code == 200:
				j = s.json()
				results = j.get('results') or []
				if results:
					return results[0], s.status_code, search_url
			return None, resp.status_code, primary_url
		logger.info(f'OpenAlex lookup returned status {resp.status_code} for DOI {doi}')
		return None, resp.status_code, primary_url
	except Exception as e:
		logger.error('OpenAlex query failed', exception=e)
		return None, None, primary_url


def _query_semanticscholar(doi: str):
	url = f"https://api.semanticscholar.org/graph/v1/paper/DOI:{quote(doi)}?fields=title,authors,year,venue,abstract,citationCount,referenceCount,fieldsOfStudy,externalIds,topics"
	try:
		resp = requests.get(url, timeout=10)
		if resp.status_code == 200:
			return resp.json(), resp.status_code, url
		logger.info(f'Semantic Scholar lookup returned status {resp.status_code} for DOI {doi}')
		return None, resp.status_code, url
	except Exception as e:
		logger.error('Semantic Scholar query failed', exception=e)
		return None, None, url


def lookup_doi(req: func.HttpRequest) -> func.HttpResponse:
	try:
		doi = None
		try:
			body = req.get_json()
			doi = body.get('doi') if isinstance(body, dict) else None
		except ValueError:
			doi = None

		if not doi:
			doi = req.params.get('doi')

		if not doi:
			return func.HttpResponse(json.dumps({'error': 'Missing DOI parameter'}), status_code=400, mimetype='application/json')

		doi = _extract_doi(doi)
		if not doi:
			return func.HttpResponse(json.dumps({'error': 'Unable to parse DOI'}), status_code=400, mimetype='application/json')

		oa_result, oa_status, oa_url = _query_openalex(doi)
		ss_result, ss_status, ss_url = _query_semanticscholar(doi)
		ar_result, ar_status, ar_url = _query_arxiv(doi)

		providers = {
			'openalex': {'data': _build_response_from_openalex(oa_result) if oa_result else None, 'status': oa_status, 'url': oa_url},
			'semanticscholar': {'data': _build_response_from_semanticscholar(ss_result) if ss_result else None, 'status': ss_status, 'url': ss_url},
			'arxiv': {'data': ar_result if ar_result else None, 'status': ar_status, 'url': ar_url},
		}

		log = {
			'timestamp': datetime.utcnow().isoformat() + 'Z',
			'providers_tried': [
				{'provider': 'openalex', 'url': oa_url, 'http_status': oa_status},
				{'provider': 'semanticscholar', 'url': ss_url, 'http_status': ss_status},
				{'provider': 'arxiv', 'url': ar_url, 'http_status': ar_status},
			],
			'final_source': None,
			'contributions': {},
		}

		if not any(providers[p]['data'] for p in providers):
			not_found_body = {'error': 'DOI not found in OpenAlex, Semantic Scholar, or arXiv', 'log': log}
			return func.HttpResponse(json.dumps(not_found_body), status_code=404, mimetype='application/json')

		fields = ['title', 'authors', 'venue', 'publication_date', 'document_type', 'citation_count_cited_by', 'citation_count_references', 'keywords', 'abstract']

		def completeness_score(data: dict) -> int:
			if not data:
				return 0
			score = 0
			for f in fields:
				v = data.get(f)
				if v is None:
					continue
				if isinstance(v, (list, str)) and len(v) == 0:
					continue
				score += 1
			return score

		scores = {p: completeness_score(providers[p]['data']) for p in providers}

		pref = ['openalex', 'semanticscholar', 'arxiv']
		primary = max(sorted(providers.keys()), key=lambda k: (scores.get(k, 0), -pref.index(k)))

		ordered_providers = sorted(providers.keys(), key=lambda k: scores.get(k, 0), reverse=True)
		final = {}
		contributions = {}
		for f in fields:
			value = None
			contributor = None
			for p in ordered_providers:
				pdata = providers[p]['data']
				if not pdata:
					continue
				v = pdata.get(f)
				if v is None:
					continue
				if isinstance(v, (list, str)) and len(v) == 0:
					continue
				value = v
				contributor = p
				break
			final[f] = value
			contributions[f] = contributor
		unique_contributors = set(c for c in contributions.values() if c)
		if len(unique_contributors) == 1:
			final_source = list(unique_contributors)[0]
		else:
			final_source = 'merged'

		final['source'] = final_source
		log['final_source'] = final_source
		log['contributions'] = contributions
		final['log'] = log

		return func.HttpResponse(json.dumps(final, ensure_ascii=False), status_code=200, mimetype='application/json')

	except Exception as e:
		logger.error('lookup_doi failed', exception=e)
		return func.HttpResponse(json.dumps({'error': 'Internal server error'}), status_code=500, mimetype='application/json')


def _query_semanticscholar_for_references(doi: str):
	url = f"https://api.semanticscholar.org/graph/v1/paper/DOI:{quote(doi)}?fields=references.externalIds,references.paperId"
	try:
		resp = requests.get(url, timeout=15)
		if resp.status_code == 200:
			return resp.json(), resp.status_code, url
		logger.info(f'Semantic Scholar references lookup returned status {resp.status_code} for DOI {doi}')
		return None, resp.status_code, url
	except Exception as e:
		logger.error('Semantic Scholar references query failed', exception=e)
		return None, None, url


def _query_semanticscholar_for_citations(doi: str):
	"""Query Semantic Scholar for citations list (externalIds)."""
	url = f"https://api.semanticscholar.org/graph/v1/paper/DOI:{quote(doi)}?fields=citations.externalIds,citations.paperId"
	try:
		resp = requests.get(url, timeout=15)
		if resp.status_code == 200:
			return resp.json(), resp.status_code, url
		logger.info(f'Semantic Scholar citations lookup returned status {resp.status_code} for DOI {doi}')
		return None, resp.status_code, url
	except Exception as e:
		logger.error('Semantic Scholar citations query failed', exception=e)
		return None, None, url


def get_references(req: func.HttpRequest) -> func.HttpResponse:
	try:
		doi = None
		try:
			body = req.get_json()
			doi = body.get('doi') if isinstance(body, dict) else None
		except ValueError:
			doi = None

		if not doi:
			doi = req.params.get('doi')
		if not doi:
			return func.HttpResponse(json.dumps({'error': 'Missing DOI parameter'}), status_code=400, mimetype='application/json')

		doi = _extract_doi(doi)
		if not doi:
			return func.HttpResponse(json.dumps({'error': 'Unable to parse DOI'}), status_code=400, mimetype='application/json')

		oa_result, oa_status, oa_url = _query_openalex(doi)
		ss_result, ss_status, ss_url = _query_semanticscholar_for_references(doi)

		refs = set()
		if oa_result:
			refs.update(_openalex_collect_referenced_dois(oa_result))
		if ss_result:
			refs.update(_semanticscholar_collect_references(ss_result))

		log = {
			'timestamp': datetime.utcnow().isoformat() + 'Z',
			'providers_tried': [
				{'provider': 'openalex', 'url': oa_url, 'http_status': oa_status},
				{'provider': 'semanticscholar', 'url': ss_url, 'http_status': ss_status},
			],
		}

		result = {
			'doi': doi,
			'references': sorted(list(refs)),
			'count': len(refs),
			'log': log,
		}
		return func.HttpResponse(json.dumps(result, ensure_ascii=False), status_code=200, mimetype='application/json')
	except Exception as e:
		logger.error('get_references failed', exception=e)
		return func.HttpResponse(json.dumps({'error': 'Internal server error'}), status_code=500, mimetype='application/json')


def get_referred_by(req: func.HttpRequest) -> func.HttpResponse:
	"""Return DOIs that cite the input DOI (incoming citations)."""
	try:
		doi = None
		try:
			body = req.get_json()
			doi = body.get('doi') if isinstance(body, dict) else None
		except ValueError:
			doi = None

		if not doi:
			doi = req.params.get('doi')
		if not doi:
			return func.HttpResponse(json.dumps({'error': 'Missing DOI parameter'}), status_code=400, mimetype='application/json')

		doi = _extract_doi(doi)
		if not doi:
			return func.HttpResponse(json.dumps({'error': 'Unable to parse DOI'}), status_code=400, mimetype='application/json')

		oa_result, oa_status, oa_url = _query_openalex(doi)
		oa_id = None
		if oa_result:
			oa_id = oa_result.get('id')

		oa_citing = _openalex_collect_citing_dois(oa_id) if oa_id else set()

		ss_result, ss_status, ss_url = _query_semanticscholar_for_citations(doi)
		ss_citing = _semanticscholar_collect_citations(ss_result) if ss_result else set()

		combined = set()
		combined.update(oa_citing)
		combined.update(ss_citing)

		log = {
			'timestamp': datetime.utcnow().isoformat() + 'Z',
			'providers_tried': [
				{'provider': 'openalex', 'url': oa_url, 'http_status': oa_status},
				{'provider': 'semanticscholar', 'url': ss_url, 'http_status': ss_status},
			],
		}

		result = {
			'doi': doi,
			'referred_by': sorted(list(combined)),
			'count': len(combined),
			'log': log,
		}
		return func.HttpResponse(json.dumps(result, ensure_ascii=False), status_code=200, mimetype='application/json')
	except Exception as e:
		logger.error('get_referred_by failed', exception=e)
		return func.HttpResponse(json.dumps({'error': 'Internal server error'}), status_code=500, mimetype='application/json')


