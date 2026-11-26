"""Validate local WhatsApp DTO v2 against frozen, local-only schemas."""
import json
from functools import lru_cache
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

@lru_cache(maxsize=8)
def validator(definition):
    root=Path(__file__).resolve().parent.parent
    directory=root/'Проект-локального-разбора'/'схемы'
    paths=[root/'Проект-WhatsApp-контракта'/'local-v2.schema.json']+[directory/name for name in (
        'серверный-api-v3.schema.json','серверный-api.schema.json','локальный-api.schema.json',
        'локальный-api-v3.schema.json','ocr-dadata-v3.schema.json')]
    docs=[json.loads(path.read_text()) for path in paths]
    registry=Registry().with_resources((doc['$id'],Resource.from_contents(doc)) for doc in docs)
    return Draft202012Validator({'$ref':docs[0]['$id']+'#/$defs/'+definition},registry=registry,format_checker=FormatChecker())


def valid(definition, value): return validator(definition).is_valid(value)
