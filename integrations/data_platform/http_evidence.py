"""Offline evidence journeys using actual DataHub HTTP endpoints."""
import hashlib
import base64
import io
import json
from xml.etree import ElementTree
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZipInfo

from http_workbench import checked


def annual(client, directory, evidence):
    route = '/api/v1/public-company'
    response = checked(client.get(route + '/annual-metrics', params={'start_year': 2025, 'end_year': 2025}))
    if response.status_code != 200:
        return {'status': response.status_code}
    value = response.json()
    year = value['years'][0]
    facts = {fact['metric']: fact for fact in year['facts']}
    metrics = ('revenue', 'operating_income', 'net_income')
    original = checked(client.get(route + '/sources/2025'))
    digest = hashlib.sha256(original.content).hexdigest()
    evidence.append({'annual_year': 2025, 'sha256': digest})
    baseline = checked(client.get(route + '/backtest')).json()
    predictions = baseline.get('predictions', [])
    wrong = checked(client.get(route + '/annual-metrics', params={'start_year': 2025, 'end_year': 2026}))
    # Deliberate mutation of the private snapshot only. Fail closed is the expected business response.
    source = directory / 'work/public-company/msft-2016-2025/ar2025.html'
    with source.open('ab') as stream:
        stream.write(b'\nsynthetic-integrity-probe')
    corrupt = client.get(route + '/sources/2025')
    if corrupt.status_code not in (200, 503):
        checked(corrupt)
    return {'ticker': value.get('ticker'), 'data_kind': value.get('data_kind'), 'currency': value.get('currency'),
            'year': year.get('fiscal_year'), 'amounts': [year['amounts'].get(key) for key in metrics],
            'reported': [facts[key].get('reported_value') for key in metrics],
            'reported_units': [facts[key].get('unit') for key in metrics],
            'source_bound': original.status_code == 200 and digest == year['source'].get('source_sha256')
            and digest == original.headers.get('X-Source-SHA256') and all(
                facts[key].get('source_sha256') == digest for key in metrics),
            'predicted_years': [point['year'] for point in predictions],
            'training_windows_valid': bool(predictions) and all(
                point['training_years'] == list(range(point['year'] - 3, point['year'])) for point in predictions),
            'future_rejected': wrong.status_code, 'corruption_status': corrupt.status_code,
            'corruption_code': corrupt.json().get('error', {}).get('code') if corrupt.status_code == 503 else None}


def document_bytes(text, file_format):
    result = io.BytesIO()
    if file_format == 'docx':
        with ZipFile(result, 'w') as archive:
            archive.writestr(ZipInfo('[Content_Types].xml'), '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
            archive.writestr(ZipInfo('_rels/.rels'), '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
            archive.writestr(ZipInfo('word/document.xml'), '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>'
                             + escape(text) + '</w:t></w:r></w:p></w:body></w:document>')
    else:
        from reportlab.pdfgen.canvas import Canvas
        canvas = Canvas(result, invariant=1, pageCompression=0)
        canvas.drawString(50, 780, text)
        canvas.save()
    return result.getvalue()


def retrieval(client, login, evidence):
    route = '/api/v1/knowledge'
    initialized = checked(client.post(route + '/semantic-initialize', timeout=40)).json()
    revision = initialized.get('provenance', {}).get('revision')
    if initialized.get('status') != 'ready' or not revision:
        raise RuntimeError('Local semantic weights did not initialize')
    evidence.append({'local_model_revision': revision})
    results = {}
    identifiers = []
    search = route + '/hybrid-search'
    for file_format, text, location in (
        ('docx', '供应商验收制度要求两名审核人复核凭证并登记验收编号。', 'DOCX paragraph 1;'),
        ('pdf', 'Expense policy requires independent approval before reimbursement.', 'PDF page 1;'),
    ):
        version = 'synthetic-' + file_format
        raw = document_bytes(text, file_format)
        digest = hashlib.sha256(raw).hexdigest()
        uploaded = checked(client.post(route + '/upload', files={'file': ('fixture.' + file_format, raw)},
                                       data={'title': text, 'version': version, 'effective_date': '2026-03-01'}))
        if uploaded.status_code != 201:
            return {'upload': uploaded.status_code, 'format': file_format}
        source = uploaded.json()
        identifier = source['source_id']
        identifiers.append(identifier)
        evidence.append({'uploaded': file_format, 'sha256': digest})
        params = {'q': text, 'version': version, 'as_of': '2026-03-01'}
        body = checked(client.get(search, params=params)).json()
        hits = body.get('matches', [])
        top = hits[0] if hits else {}
        original = checked(client.get(route + '/sources/' + identifier))
        early = checked(client.get(search, params={**params, 'as_of': '2026-02-28'})).json()
        wrong_version = checked(client.get(search, params={**params, 'version': 'absent'})).json()
        excerpt = top.get('matched_text', '')
        results[file_format] = {
            'matches': len(hits), 'method': body.get('method'), 'both_ranks': set(top.get('ranks', {})) == {'bm25','semantic'},
            'citation_valid': body.get('citation_validation', {}).get('valid'),
            'locator_matches': top.get('locator', '').startswith(location),
            'excerpt_matches': text in excerpt and hashlib.sha256(excerpt.encode()).hexdigest() == top.get('chunk_sha256'),
            'source_matches': original.content == raw and source.get('source_sha256') == digest
            and top.get('source_sha256') == digest and top.get('source_id') == identifier,
            'revision_matches': top.get('model_revision') == revision,
            'early_empty': early.get('matches') == [], 'wrong_version_empty': wrong_version.get('matches') == []}
    login('admin-b')
    results['foreign_source_codes'] = [checked(client.get(route + '/sources/' + sid)).status_code for sid in identifiers]
    results['foreign_empty'] = checked(client.get(search, params={
        'q': '供应商验收制度', 'as_of': '2026-03-01'})).json().get('matches') == []
    return results


def seed_reports(core, identity, org):
    database = identity.tenant_engine(org)
    batches = {}
    hashes = []
    for index in range(24):
        period = f'{2025 + index // 12}-{1 + index % 12:02d}'
        amount = f'{101 + index}.01'
        common = {'posting_date': period + '-03', 'voucher_no': 'REPORT-' + period,
                  'currency': 'CNY', 'department_code': 'D01'}
        rows = [dict(common, line_no=1, account_code='1002', debit=amount, credit='0'),
                dict(common, line_no=2, account_code='6001', debit='0', credit=amount)]
        digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
        hashes.append(digest)
        batch = core.ingest(database, rows, digest, 'synthetic-report', kind='simulated', trusted_bootstrap=True)
        if batch['accepted_rows'] != 2:
            raise RuntimeError('Long report seed rejected')
        batches[period] = batch['batch_id']
    return batches, hashlib.sha256(''.join(hashes).encode()).hexdigest()


def long_reports(client, batches, evidence):
    from openpyxl import load_workbook
    from pypdf import PdfReader

    params = {'start_period': '2025-01', 'end_period': '2026-12', 'currency': 'CNY'}
    exports = {}
    for extension in ('pdf', 'docx', 'xlsx'):
        response = checked(client.get('/api/v1/exports/finance.' + extension, params=params))
        if response.status_code != 200:
            return {extension: response.status_code}
        exports[extension] = response.content
        evidence.append({'export': extension, 'sha256': hashlib.sha256(response.content).hexdigest()})
    pages = [''.join((page.extract_text() or '').split())
             for page in PdfReader(io.BytesIO(exports['pdf'])).pages]
    namespace = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    with ZipFile(io.BytesIO(exports['docx'])) as archive:
        document = ElementTree.fromstring(archive.read('word/document.xml'))
    paragraphs = [''.join(node.text or '' for node in paragraph.iter(namespace + 't'))
                  for paragraph in document.iter(namespace + 'p')]
    sections = {}
    current = None
    for paragraph in paragraphs:
        if paragraph.endswith(' · CNY') and paragraph[:7] in batches:
            current = paragraph[:7]
            sections[current] = []
        elif current:
            sections[current].append(paragraph)
    workbook = load_workbook(io.BytesIO(exports['xlsx']), read_only=True)
    try:
        rows = list(workbook.active.values)
    finally:
        workbook.close()
    sheet = {row[0]: dict(zip(rows[2], row)) for row in rows[3:]}
    pdf_hits, docx_hits, xlsx_hits = 0, 0, 0
    for index, (period, batch) in enumerate(sorted(batches.items())):
        amount = f'{101 + index}.01'
        pdf_hits += sum(f'期间{period}·CNY' in page and batch in page and '收入'+amount in page
                        for page in pages) == 1
        docx_hits += f'收入：{amount}' in sections.get(period, []) and f'来源批次：{batch}' in sections.get(period, [])
        row = sheet.get(period, {})
        xlsx_hits += row.get('revenue') == amount and row.get('batch_ids') == batch and row.get('currency') == 'CNY'
    return {'pdf_multipage': len(pages) > 1, 'pdf_same_page': pdf_hits,
            'docx_same_section': docx_hits, 'xlsx_same_row': xlsx_hits}


def word_capture(client, batches):
    response = checked(client.get('/api/v1/exports/finance.docx', params={
        'start_period':'2025-01','end_period':'2026-12','currency':'CNY'}))
    if response.status_code != 200:
        raise RuntimeError('Synthetic Word export failed')
    return {'docx':base64.b64encode(response.content).decode('ascii'),'batches':batches}
