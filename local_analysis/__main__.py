"""Launch the isolated local API on IPv4 loopback with explicitly supplied paths."""
import argparse
import os
from functools import partial
from importlib.util import find_spec
import uvicorn
from .app import create_app


def main():
    p=argparse.ArgumentParser(description='Local analysis API; working Markdown is unchanged.')
    p.add_argument('--archive',required=True,help='Read-only collector archive')
    p.add_argument('--state',help='Separate local SQLite state file (required for Telegram)')
    p.add_argument('--source', choices=('telegram', 'whatsapp'), default='telegram')
    p.add_argument('--session', help='WAHA session identifier (required for WhatsApp)')
    p.add_argument('--namespace',required=True,help='Stable UUID for this archive')
    p.add_argument('--port',type=int,default=8769)
    p.add_argument('--enable-analysis',action='store_true',help='Explicitly enable OpenRouter analysis')
    p.add_argument('--ledger',help='Separate collector analysis ledger, required with --enable-analysis')
    args=p.parse_args()
    if not 1<=args.port<=65535: p.error('port must be 1..65535')
    password=os.environ.get('LOCAL_ANALYSIS_PASSWORD')
    if not password: p.error('set LOCAL_ANALYSIS_PASSWORD in the process environment')
    if not args.state: p.error('--state is required')
    if args.source == 'whatsapp' and not args.session: p.error('--session is required for WhatsApp')
    if args.source == 'telegram' and args.session: p.error('--session applies only to WhatsApp')
    analysis_hook=None
    if args.enable_analysis:
        key=os.environ.get('OPENROUTER_API_KEY')
        if not args.ledger: p.error('--ledger is required with --enable-analysis')
        if not key: p.error('set OPENROUTER_API_KEY in the process environment')
        if find_spec('jsonschema') is None: p.error('jsonschema is required for OpenRouter response validation')
        from .run_analysis import run_analysis
        analysis_hook=partial(run_analysis,api_key=key)

    from .target_config import from_environment
    try: target_client=from_environment(os.environ)
    except ValueError as exc: p.error(str(exc))
    if target_client and not args.ledger: p.error('--ledger is required for configured agent target')
    app=create_app(args.archive,args.state,namespace=args.namespace,password=password,origin=f'http://127.0.0.1:{args.port}',analysis_hook=analysis_hook,ledger_path=args.ledger,target_client=target_client,source_kind=args.source,source_session=args.session)

    uvicorn.run(app,host='127.0.0.1',port=args.port,access_log=False,log_level='warning',server_header=False)

if __name__=='__main__': main()
