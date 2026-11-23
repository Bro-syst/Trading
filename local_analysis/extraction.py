"""Selected-file extraction. No archive paths or persistent storage are owned here."""
import hashlib
import io
import re
import subprocess
import time


def _cancelled(c):
    return bool(c and (c.is_requested() if callable(getattr(c, 'is_requested', None)) else getattr(c, 'is_requested', False)))


def _error(code):
    return {'stage': 'extraction', 'code': code, 'message': code, 'retryable': code in {'timeout', 'time_limit', 'ocr_failed'}}


def _pdf_tree_valid(pdf, deadline, cancellation):
    """Check bounded page-tree structure; a repaired count is not a proof of extent."""
    reference = re.compile(r'(\d+)\s+\d+\s+R')
    seen = set()
    def ref(value):
        match = reference.fullmatch(value.strip())
        if not match: raise ValueError('invalid reference')
        return int(match.group(1))
    def visit(xref, depth):
        if _cancelled(cancellation): raise InterruptedError
        if time.monotonic() >= deadline: raise TimeoutError
        if depth > 100 or len(seen) >= 10000 or xref <= 0 or xref in seen:
            raise ValueError('invalid page tree')
        seen.add(xref)
        kind = pdf.xref_get_key(xref, 'Type')
        if kind == ('name', '/Page'): return 1
        if kind != ('name', '/Pages'): raise ValueError('invalid page node')
        count_type, count = pdf.xref_get_key(xref, 'Count')
        kids_type, kids = pdf.xref_get_key(xref, 'Kids')
        if count_type != 'int' or int(count) < 0: raise ValueError('invalid count')
        if kids_type == 'xref': kids = pdf.xref_object(ref(kids))
        elif kids_type != 'array': raise ValueError('invalid kids')
        kids = kids.strip()
        if not kids.startswith('[') or not kids.endswith(']'): raise ValueError('invalid kids')
        content = kids[1:-1]
        children = []
        cursor = 0
        for match in reference.finditer(content):
            if _cancelled(cancellation): raise InterruptedError
            if time.monotonic() >= deadline: raise TimeoutError
            if len(children) >= 10000: raise ValueError('page tree limit')
            gap = content[cursor:match.start()]
            if (children and not gap) or gap.strip(): raise ValueError('invalid child')
            children.append(int(match.group(1)))
            cursor = match.end()
        if content[cursor:].strip(): raise ValueError('invalid child')
        actual = sum(visit(child, depth + 1) for child in children)
        if actual != int(count): raise ValueError('count mismatch')
        return actual
    try:
        kind, pages = pdf.xref_get_key(pdf.pdf_catalog(), 'Pages')
        return kind == 'xref' and visit(ref(pages), 0) == len(pdf)
    except (ValueError, RuntimeError, IndexError, TypeError):
        return False


def _tesseract(data, timeout, cancellation):
    proc = subprocess.Popen(['tesseract', 'stdin', 'stdout', '-l', 'rus+eng'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        # communicate handles both pipes without deadlocking; cancellation is checked between short waits.
        deadline = time.monotonic() + timeout
        first = True
        while True:
            if _cancelled(cancellation):
                raise InterruptedError
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            try:
                out, _ = proc.communicate(input=data if first else None, timeout=min(.2, remaining))
                if proc.returncode:
                    raise RuntimeError('ocr_failed')
                return out.decode('utf-8')
            except subprocess.TimeoutExpired:
                first = False
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()


def extract(context, selected_file, budget, cancellation, *, reader=None, ocr=None):
    start = time.monotonic()
    fid = selected_file['file_version_id']
    result = {k: context[k] for k in ('task_id', 'run_id', 'task_revision')}
    result.update(file_version_id=fid, outcome='completed', document=None, prepared_pages=[], ocr_required_page_numbers=[], page_ocr_evidence=[], usage={'files_used': 0, 'pages_used': 0, 'elapsed_ms': 0}, error=None)
    doc = {'kind': 'ocr_document', 'file_version_id': fid, 'sha256': selected_file.get('sha256'), 'mime_type': selected_file.get('mime_type'), 'total_pages': None, 'status': 'failed', 'pages': [], 'issues': []}
    def fail(code, issue=None):
        result['outcome'] = 'cancelled' if code == 'cancelled' else 'failed'
        result['error'] = _error(code)
        if issue and issue not in doc['issues']: doc['issues'].append(issue)
        if doc['pages']: doc['status'] = 'partial'
        result['document'] = doc if doc['sha256'] and code not in {'integrity_mismatch', 'incomplete_read', 'file_too_large'} else None
    try:
        if selected_file['availability'] == 'missing':
            doc.update(sha256=None, status='not_attempted', issues=['file_missing'])
            result['document'] = doc
            return result
        if _cancelled(cancellation): raise InterruptedError
        if budget['files_remaining'] <= 0 or budget['task_seconds_remaining'] <= 0: raise RuntimeError('budget_exceeded')
        if selected_file['size_bytes'] > budget['bytes_per_file']: raise RuntimeError('file_too_large')
        if reader is None: raise RuntimeError('incomplete_read')
        data = reader.read(budget['bytes_per_file'] + 1) if hasattr(reader, 'read') else reader(budget['bytes_per_file'] + 1)
        result['usage']['files_used'] = 1
        if len(data) > budget['bytes_per_file']: raise RuntimeError('file_too_large')
        if len(data) != selected_file['size_bytes'] or hashlib.sha256(data).hexdigest() != selected_file['sha256']: raise RuntimeError('integrity_mismatch')
        if data.startswith(b'%PDF-'): fmt = 'application/pdf'
        elif data.startswith(b'\x89PNG\r\n\x1a\n'): fmt = 'image/png'
        elif data.startswith(b'\xff\xd8\xff'): fmt = 'image/jpeg'
        else: raise RuntimeError('unsupported')
        doc['mime_type'] = fmt
        from PIL import Image
        pdf = None
        repaired = False
        if fmt == 'application/pdf':
            try:
                import fitz
                pdf = fitz.open(stream=data, filetype='pdf')
                if pdf.needs_pass: raise RuntimeError('encrypted_file')
            except RuntimeError: raise
            except ImportError: raise
            except Exception as exc:
                if 'password' in str(exc).lower(): raise RuntimeError('encrypted_file')
                raise RuntimeError('corrupt')
            total = len(pdf)
            if not total: raise RuntimeError('corrupt')
            # MuPDF can repair a tree or return placeholder pages without
            # reporting repair. Neither case proves the original extent.
            repaired = bool(pdf.is_repaired) or not _pdf_tree_valid(
                pdf, start + budget['task_seconds_remaining'], cancellation)
        else: total = 1
        doc['total_pages'] = None if repaired else total
        if repaired: doc['issues'].append('corrupt')
        limit = min(total, budget['pages_remaining'], budget['pdf_pages_per_file'] if pdf else total)
        page_xrefs = set()
        for n in range(1, limit + 1):
            if _cancelled(cancellation): raise InterruptedError
            remaining = budget['task_seconds_remaining'] - (time.monotonic() - start)
            if remaining <= 0: raise RuntimeError('time_limit')
            result['usage']['pages_used'] += 1
            text = None
            if pdf:
                try:
                    page = pdf[n-1]
                    xref = page.xref
                    if (xref <= 0 or xref in page_xrefs or
                            pdf.xref_get_key(xref, 'Type') != ('name', '/Page')):
                        raise ValueError('invalid page')
                    page_xrefs.add(xref)
                except MemoryError:
                    raise
                except Exception:
                    doc['total_pages'] = None
                    raise RuntimeError('corrupt')
                try:
                    text = page.get_text() or ''
                    rect = page.rect
                    if rect.width * rect.height > budget['pixels_per_page']: raise RuntimeError('pixel_limit')
                    pix = page.get_pixmap(alpha=False)
                    if pix.width * pix.height > budget['pixels_per_page']: raise RuntimeError('pixel_limit')
                    image = pix.tobytes('png')
                except RuntimeError: raise
                except Exception: raise RuntimeError('render_failed')
                state = 'present' if text else 'empty'
            else:
                try:
                    with Image.open(io.BytesIO(data)) as im:
                        if im.width * im.height > budget['pixels_per_page']: raise RuntimeError('pixel_limit')
                        im.verify()
                except RuntimeError: raise
                except Exception: raise RuntimeError('corrupt')
                image = data
                state = 'not_applicable'
            mime = 'image/png' if pdf else fmt
            result['prepared_pages'].append({'file_version_id': fid, 'page_number': n, 'mime_type': mime, 'size_bytes': len(image), 'sha256': hashlib.sha256(image).hexdigest(), 'content': image})
            # Unknown completeness always requires OCR, including text and mixed PDF pages.
            result['ocr_required_page_numbers'].append(n)
            result['page_ocr_evidence'].append({'file_version_id': fid, 'page_number': n, 'inspection': 'unknown', 'images': 'unknown', 'text_layer_completeness': 'unknown'})
            entry = {'page_number': n, 'text_layer_state': state, 'ocr_state': 'not_attempted', 'coverage': 'unknown', 'text_layer': text or None, 'ocr_text': None, 'issues': ['coverage_unknown']}
            doc['pages'].append(entry)
            try:
                entry['ocr_text'] = (ocr or _tesseract)(image, min(budget['ocr_seconds_per_page'], remaining), cancellation)
                entry['ocr_state'] = 'complete'
            except (InterruptedError, TimeoutError): raise
            except Exception:
                entry['ocr_state'] = 'failed'; entry['issues'].append('ocr_failed'); raise RuntimeError('ocr_failed')
        if limit < total: raise RuntimeError('page_limit' if pdf and budget['pdf_pages_per_file'] < total and budget['pdf_pages_per_file'] <= budget['pages_remaining'] else 'budget_exceeded')
        if repaired: raise RuntimeError('corrupt')
        doc.update(status='complete', issues=['coverage_unknown'])
        result['document'] = doc
    except InterruptedError: fail('cancelled')
    except TimeoutError: fail('timeout', 'timeout')
    except MemoryError: fail('memory_limit', 'resource_limit')
    except ImportError: fail('resource_limit', 'resource_limit')
    except Exception as exc:
        code = str(exc) if str(exc) in {'budget_exceeded','file_too_large','incomplete_read','integrity_mismatch','unsupported','corrupt','encrypted_file','page_limit','pixel_limit','render_failed','ocr_failed','time_limit'} else 'corrupt'
        fail(code, code if code in {'unsupported','corrupt','page_limit','pixel_limit','render_failed','ocr_failed'} else None)
    finally:
        result['usage']['elapsed_ms'] = max(0, int((time.monotonic() - start) * 1000))
        if 'pdf' in locals() and pdf is not None: pdf.close()
    return result
