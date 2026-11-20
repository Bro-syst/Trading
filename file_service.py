"""Shared file operations for the local HTTP adapters.

Callers own transactions, rollback and cleanup of paths collected in ``saved``.
"""
import trading as trading
import web_core as core


async def wait_file_worker(operation):
    """Finish tracking a file write before the owner handles cancellation."""
    import asyncio
    from anyio import CancelScope

    worker = asyncio.create_task(operation)
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        with CancelScope(shield=True):
            while not worker.done():
                try:
                    await asyncio.shield(worker)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    break
        if not worker.cancelled():
            worker.exception()
        raise


def download(db, root, document_id):
    record = trading.row(db, 'documents', document_id)
    document = next((item for item in core.documents(db, root, record['company_id'])
                    if item['id'] == record['id']), None)
    trading.require(document is not None, 'Документ недоступен')
    valid_invoice = not document['invoice_id'] or bool(db.execute(
        'SELECT 1 FROM invoices WHERE id=? AND company_id=?',
        (document['invoice_id'], record['company_id']),
    ).fetchone())
    return read_private_download(root, record, document['intact'], valid_invoice)


def read_private_download(root, record, intact, valid_invoice):
    trading.require(intact and valid_invoice,
                    'Файл отсутствует, изменён или неправильно связан с предложением')
    data = trading.safe(root, record['path']).read_bytes()
    trading.require(trading.sha(data) == record['sha256'], 'Документ изменён')
    return record['name'], data


def public_download(db, root, token):
    return core.shared_document(db, root, token)


def upload(db, root, term_id, payload, saved):
    return core.upload_documents(db, root, term_id, payload, saved)


def share(db, root, term_id, document_id, payload):
    return core.set_document_share(db, root, term_id, document_id, payload)
