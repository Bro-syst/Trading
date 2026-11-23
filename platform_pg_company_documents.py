"""Reassociate position documents while retaining the prior company records."""
from uuid import UUID

from sqlalchemy import text

import platform_pg_card_edit
import trading


async def move_position_documents(session, root, row, snapshot, new_company_id, invoice_id, reason, saved):
    """Copy linked documents to the chosen company inside the caller's transaction.

    Legacy company-wide readers may still expose the original records. A new
    document record and file retain that behavior and prevent changing historical
    public links or other offers. The position keeps its source attachment links.
    """
    for record in sorted(snapshot['documents'], key=lambda item: item['document_id']):
        document = (await session.execute(text('''
            SELECT d.*, dc.classification, dc.invoice_id
            FROM documents d LEFT JOIN document_classification dc ON dc.document_id=d.id
            WHERE d.id=:id FOR UPDATE OF d
        '''), {'id': record['document_id']})).mappings().one_or_none()
        if document is None or document['company_id'] != row['company_id']:
            raise ValueError('position document company mismatch')
        if (document['invoice_id'] is not None or record['link']['role'] == 'invoice') and invoice_id is None:
            raise ValueError('invoice document requires a compatible invoice')
        original = trading.safe(root, document['path'])
        if not original.is_file() or original.stat().st_size > 20 * 1024 * 1024:
            raise ValueError('position document is unavailable')
        raw = original.read_bytes()
        if trading.sha(raw) != document['sha256'] or document['sha256'] != record['link']['sha256']:
            raise ValueError('position document is unavailable')
        path = trading.save_file(root, 'source-v1/documents', '.bin', raw)
        saved.append(path)
        document_id = await session.scalar(text('''
            INSERT INTO documents(message_id,company_id,name,path,sha256,status)
            VALUES (:message,:company,:name,:path,:sha,'unverified') RETURNING id
        '''), {'message': document['message_id'], 'company': new_company_id, 'name': document['name'],
               'path': path, 'sha': document['sha256']})
        if document['classification'] is not None:
            await session.execute(text('''
                INSERT INTO document_classification(document_id,classification,invoice_id)
                VALUES (:id,:classification,:invoice)
            '''), {'id': document_id, 'classification': document['classification'],
                   'invoice': invoice_id if document['classification'] == 'invoice' else None})
        revision = await session.scalar(text('''
            UPDATE s1_position_document SET document_id=:document,revision=revision+1
            WHERE installation_namespace=:namespace AND position_id=:position AND link_id=:link
              AND document_id=:old_document AND active RETURNING revision
        '''), {'namespace': row['installation_namespace'], 'position': row['position_id'],
               'link': UUID(record['link_id']), 'old_document': document['id'], 'document': document_id})
        if revision is None:
            raise ValueError('position document link changed')
        await platform_pg_card_edit._history(session, 'document', document_id, 'company_relink', {
            'previous_document_id': document['id'], 'before_company_id': row['company_id'],
            'after_company_id': new_company_id, 'position_id': str(row['position_id']), 'reason': reason,
        })
        record.update(document_id=document_id, revision=str(revision), status='unverified', availability='available')
