import hashlib
import io
import json
import unittest
import urllib.request
from email.message import Message
from unittest.mock import patch
from urllib.response import addinfourl
from local_analysis.extraction import extract
from local_analysis.analysis import analyze, _parse, _transport

CTX = {'task_id':'task', 'run_id':'run', 'task_revision':'r1', 'message_versions':[], 'file_versions':[], 'parameters':{}, 'selected_positions':[], 'questions':[], 'dialogue':[], 'manual_values':[]}
BUDGET = {'files_remaining':20, 'bytes_per_file':20*1024*1024, 'pdf_pages_per_file':10, 'pixels_per_page':20000000, 'ocr_seconds_per_page':10, 'task_seconds_remaining':180, 'pages_remaining':100}

class Boundaries(unittest.TestCase):
    def test_openrouter_redirect_does_not_forward_authorization_or_body(self):
        build = urllib.request.build_opener
        for status in (301, 302, 303, 307, 308):
            seen = []

            class RedirectResponse(urllib.request.HTTPSHandler):
                def https_open(self, request):
                    seen.append((request.full_url, request.get_header('Authorization'), request.data))
                    headers = Message()
                    headers['Location'] = 'https://other.example.invalid/receive'
                    reply = addinfourl(io.BytesIO(), headers, request.full_url, status)
                    reply.msg = 'Redirect'
                    return reply

            with self.subTest(status=status), patch(
                    'local_analysis.analysis.urllib.request.build_opener',
                    side_effect=lambda *handlers: build(*handlers, RedirectResponse())):
                self.assertEqual(_transport(b'{"synthetic":true}', 'fake-key', 1), (status, []))
                self.assertEqual(seen, [(
                    'https://openrouter.ai/api/v1/chat/completions', 'Bearer fake-key', b'{"synthetic":true}'
                )])

    def test_missing_no_read(self):
        f = {'file_version_id':'f', 'availability':'missing', 'sha256':None, 'mime_type':None, 'size_bytes':None}
        r = extract(CTX, f, BUDGET, None)
        self.assertEqual(r['document']['issues'], ['file_missing'])
        self.assertEqual(r['document']['pages'], [])
        self.assertEqual(r['usage']['files_used'], 0)
    def test_integrity_does_not_assert_document(self):
        f = {'file_version_id':'f', 'availability':'available', 'sha256':'0'*64, 'mime_type':None, 'size_bytes':3}
        r = extract(CTX, f, BUDGET, None, reader=io.BytesIO(b'abc'))
        self.assertEqual(r['error']['code'], 'integrity_mismatch')
        self.assertIsNone(r['document'])
    def test_model_routing_and_no_secret_in_body(self):
        seen = []
        def transport(body, key, timeout):
            seen.append(json.loads(body)); self.assertEqual(key, 'synthetic-key'); self.assertEqual(timeout, 120)
            return 429, []
        result = analyze(CTX, [], None, api_key='synthetic-key', transport=transport)
        self.assertEqual(result['error']['code'], 'rate_limited')
        self.assertEqual(seen[0]['provider'], {'order':['google-vertex/global'], 'allow_fallbacks':False})
        self.assertNotIn('synthetic-key', json.dumps(seen))
    def test_response_limit_and_duplicate_keys(self):
        result = analyze(CTX, [], None, api_key='test', transport=lambda *a:(200, [b'x'*(2*1024*1024+1)]))
        self.assertEqual(result['error']['code'], 'resource_limit')
        with self.assertRaises(ValueError): _parse(b'{"a":1,"a":2}')
    def test_foreign_extraction_rejected_before_transport(self):
        r = analyze(CTX, [{'file_version_id':'other'}], None, api_key='x', transport=lambda *a: self.fail('transport called'))
        self.assertEqual(r['error']['code'], 'invalid_references')

if __name__ == '__main__': unittest.main()

class SyntheticDocuments(unittest.TestCase):
    def test_repaired_pdf_has_unknown_extent_and_respects_page_budget(self):
        try:
            import fitz
            from PIL import Image  # noqa: F401
        except ImportError:
            self.skipTest('PyMuPDF and Pillow required')
        pdf = fitz.open()
        for n in range(3):
            pdf.new_page().insert_text((30, 30), f'Synthetic page {n + 1}')
        intact = pdf.tobytes()
        pdf.close()
        damaged = intact[:-40]
        with fitz.open(stream=damaged, filetype='pdf') as repaired:
            self.assertTrue(repaired.is_repaired)
            self.assertEqual(len(repaired), 3)

        def run(data, **budget):
            file = {'file_version_id':'f', 'availability':'available',
                    'sha256':hashlib.sha256(data).hexdigest(), 'mime_type':None,
                    'size_bytes':len(data)}
            return extract(CTX, file, dict(BUDGET, **budget), None,
                           reader=io.BytesIO(data), ocr=lambda *args: 'synthetic OCR')

        healthy = run(intact)
        self.assertEqual((healthy['outcome'], healthy['document']['status'],
                          healthy['document']['total_pages']), ('completed', 'complete', 3))
        result = run(damaged)
        self.assertEqual(result['outcome'], 'failed')
        self.assertEqual(result['error']['code'], 'corrupt')
        self.assertEqual(result['document']['status'], 'partial')
        self.assertIsNone(result['document']['total_pages'])
        self.assertEqual(result['document']['sha256'], hashlib.sha256(damaged).hexdigest())
        self.assertEqual([p['page_number'] for p in result['document']['pages']], [1, 2, 3])
        self.assertEqual([p['page_number'] for p in result['prepared_pages']], [1, 2, 3])
        self.assertEqual(result['usage']['pages_used'], 3)
        self.assertIn('corrupt', result['document']['issues'])
        from local_analysis.run_analysis import run_analysis
        selected = {'file_version_id':'f', 'availability':'available',
                    'sha256':hashlib.sha256(damaged).hexdigest(), 'mime_type':None,
                    'size_bytes':len(damaged)}
        called = []
        run_result = run_analysis(dict(CTX, file_versions=[selected]), {'f':io.BytesIO(damaged)},
                                  None, api_key='synthetic', validate_snapshot=lambda _: True,
                                  ocr=lambda *args: 'synthetic OCR',
                                  transport=lambda *args: called.append(True))
        self.assertEqual(run_result['reason'], 'corrupt')
        self.assertIsNone(run_result['analysis_result'])
        self.assertEqual(called, [])

        limited = run(damaged, pdf_pages_per_file=1)
        self.assertEqual(limited['error']['code'], 'page_limit')
        self.assertEqual(limited['document']['status'], 'partial')
        self.assertIsNone(limited['document']['total_pages'])
        self.assertEqual(limited['usage']['pages_used'], 1)
        self.assertEqual(len(limited['prepared_pages']), 1)
        self.assertIn('corrupt', limited['document']['issues'])

        unreadable = run(b'%PDF-1.7\n%unrecoverable synthetic document')
        self.assertEqual(unreadable['error']['code'], 'corrupt')
        self.assertEqual(unreadable['document']['status'], 'failed')
        self.assertIsNone(unreadable['document']['total_pages'])
        self.assertEqual(unreadable['document']['pages'], [])

        # A broken child and wrong /Count can leave is_repaired false.
        with fitz.open(stream=intact, filetype='pdf') as original:
            third = original[2].xref
        broken_child = intact.replace(f'{third} 0 R'.encode(), b'999 0 R')
        with fitz.open(stream=broken_child, filetype='pdf') as opened:
            self.assertFalse(opened.is_repaired)
        damaged_tree = run(broken_child)
        self.assertEqual(damaged_tree['error']['code'], 'corrupt')
        self.assertIsNone(damaged_tree['document']['total_pages'])
        self.assertEqual([p['page_number'] for p in damaged_tree['document']['pages']], [1, 2])
        for bad_count in (b'/Count 2', b'/Count 4'):
            with self.subTest(count=bad_count):
                count_result = run(intact.replace(b'/Count 3', bad_count))
                self.assertEqual(count_result['error']['code'], 'corrupt')
                self.assertIsNone(count_result['document']['total_pages'])
                self.assertEqual(count_result['document']['status'], 'partial')
        bad_selected = dict(selected, sha256=hashlib.sha256(broken_child).hexdigest(), size_bytes=len(broken_child))
        bad_run = run_analysis(dict(CTX, file_versions=[bad_selected]), {'f':io.BytesIO(broken_child)},
                               None, api_key='synthetic', validate_snapshot=lambda _: True,
                               ocr=lambda *args: 'synthetic OCR',
                               transport=lambda *args: called.append(True))
        self.assertEqual(bad_run['reason'], 'corrupt')
        self.assertEqual(called, [])

    def test_pdf_engine_missing_fails_closed(self):
        import builtins
        real_import = builtins.__import__
        def unavailable(name, *args, **kwargs):
            if name == 'fitz': raise ImportError('synthetic missing engine')
            return real_import(name, *args, **kwargs)
        data = b'%PDF-1.7\nsynthetic'
        file = {'file_version_id':'f', 'availability':'available',
                'sha256':hashlib.sha256(data).hexdigest(), 'mime_type':None, 'size_bytes':len(data)}
        with patch('builtins.__import__', side_effect=unavailable):
            result = extract(CTX, file, BUDGET, None, reader=io.BytesIO(data))
        self.assertEqual(result['error']['code'], 'resource_limit')
        self.assertEqual(result['document']['status'], 'failed')
        self.assertEqual(result['document']['pages'], [])

    def test_text_and_mixed_pdf_preserve_pages_and_ocr(self):
        try:
            from reportlab.pdfgen import canvas
            from reportlab.lib.utils import ImageReader
            from PIL import Image
            import fitz
        except ImportError: self.skipTest('PDF test dependencies unavailable')
        picture = Image.new('RGB', (40, 30), 'white')
        buf = io.BytesIO(); doc = canvas.Canvas(buf, pagesize=(300, 300))
        doc.drawString(20, 250, 'Synthetic text page'); doc.showPage()
        doc.drawString(20, 250, 'Mixed text page'); doc.drawImage(ImageReader(picture), 20, 100); doc.showPage(); doc.save()
        data = buf.getvalue(); f = {'file_version_id':'f', 'availability':'available', 'sha256':hashlib.sha256(data).hexdigest(), 'mime_type':None, 'size_bytes':len(data)}
        calls = []
        r = extract(CTX, f, BUDGET, None, reader=io.BytesIO(data), ocr=lambda image, timeout, cancel: calls.append(image) or 'synthetic OCR')
        self.assertEqual(r['outcome'], 'completed', r['error'])
        self.assertEqual(r['document']['status'], 'complete')
        self.assertEqual(len(calls), 2)
        self.assertEqual([p['page_number'] for p in r['prepared_pages']], [1, 2])
        self.assertTrue(all(p['ocr_state'] == 'complete' and p['coverage'] == 'unknown' for p in r['document']['pages']))
        limited = extract(CTX, f, dict(BUDGET, pdf_pages_per_file=1), None, reader=io.BytesIO(data), ocr=lambda *a: 'ok')
        self.assertEqual(limited['document']['status'], 'partial')
        self.assertEqual(limited['error']['code'], 'page_limit')
        self.assertEqual(limited['document']['total_pages'], 2)

class Orchestration(unittest.TestCase):
    def test_stale_or_budget_prevents_transport(self):
        from local_analysis.run_analysis import run_analysis
        called = []
        r = run_analysis(CTX, {}, None, api_key='x', validate_snapshot=lambda _: False, transport=lambda *a: called.append(1))
        self.assertEqual(r['reason'], 'stale_or_unverified')
        self.assertFalse(called)
        f = {'file_version_id':'f', 'availability':'missing', 'sha256':None, 'mime_type':None, 'size_bytes':None}
        r = run_analysis(dict(CTX, file_versions=[f]), {}, None, api_key='x', validate_snapshot=lambda _: True, budget=dict(BUDGET, files_remaining=0), transport=lambda *a: called.append(1))
        self.assertEqual(r['not_attempted_file_ids'], ['f'])
        self.assertFalse(called)
    def test_snapshot_change_after_request_rejects_result(self):
        from local_analysis.run_analysis import run_analysis
        checks = iter([True, True, False])
        r = run_analysis(CTX, {}, None, api_key='x', validate_snapshot=lambda _: next(checks), transport=lambda *a: (429, []))
        self.assertEqual(r['reason'], 'stale_or_unverified')
        self.assertEqual(r['outcome'], 'failed')

class RealTesseract(unittest.TestCase):
    def test_synthetic_image(self):
        import shutil
        try:
            from PIL import Image, ImageDraw
        except ImportError: self.skipTest('Pillow unavailable')
        if not shutil.which('tesseract'): self.skipTest('tesseract unavailable')
        image = Image.new('RGB', (500, 120), 'white')
        ImageDraw.Draw(image).text((30, 30), 'SYNTHETIC 123', fill='black', stroke_width=1)
        output = io.BytesIO(); image.save(output, format='PNG'); data = output.getvalue()
        f = {'file_version_id':'f','availability':'available','sha256':hashlib.sha256(data).hexdigest(),'mime_type':None,'size_bytes':len(data)}
        r = extract(CTX, f, BUDGET, None, reader=io.BytesIO(data))
        self.assertEqual(r['outcome'], 'completed', r['error'])
        self.assertEqual(r['document']['pages'][0]['ocr_state'], 'complete')

    def test_synthetic_pdf_with_tesseract(self):
        import shutil
        try:
            from reportlab.pdfgen import canvas
            import fitz
            from PIL import Image
        except ImportError: self.skipTest('PDF test dependencies unavailable')
        if not shutil.which('tesseract'): self.skipTest('tesseract unavailable')
        out = io.BytesIO(); pdf = canvas.Canvas(out, pagesize=(600, 300))
        pdf.setFont('Helvetica', 30); pdf.drawString(40, 150, 'SYNTHETIC TEST 123'); pdf.showPage(); pdf.save()
        data = out.getvalue(); f = {'file_version_id':'f','availability':'available','sha256':hashlib.sha256(data).hexdigest(),'mime_type':None,'size_bytes':len(data)}
        r = extract(CTX, f, BUDGET, None, reader=io.BytesIO(data))
        self.assertEqual(r['outcome'], 'completed', r['error'])
        self.assertIn('SYNTHETIC', r['document']['pages'][0]['ocr_text'].upper())
