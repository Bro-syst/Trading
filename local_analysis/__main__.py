"""Launch the isolated local API on IPv4 loopback with explicitly supplied paths."""
import argparse
import os
from functools import partial
import uvicorn
from .app import create_app


def main():
    p=argparse.ArgumentParser(description='Local analysis API; working Markdown is unchanged.')
    p.add_argument('--archive',required=True,help='Read-only collector archive')
    p.add_argument('--state',required=True,help='Separate local SQLite state file')
    p.add_argument('--manual',help='Directory for messages added by hand (WhatsApp, Telegram mode only); default: next to the state file')
    p.add_argument('--source', choices=('telegram', 'whatsapp'), default='telegram')
    p.add_argument('--session', help='WAHA session identifier (required for WhatsApp)')
    p.add_argument('--namespace',required=True,help='Stable UUID for this archive')
    p.add_argument('--port',type=int,default=8769)
    p.add_argument('--collector-port',type=int,default=8768,help='Loopback port of the Telegram collector, only probed for the status light')
    p.add_argument('--enable-analysis',action='store_true',help='Explicitly enable OpenRouter analysis')
    p.add_argument('--ledger',help='Separate collector analysis ledger, required with --enable-analysis')
    args=p.parse_args()
    if not 1<=args.port<=65535: p.error('port must be 1..65535')
    if not 1<=args.collector_port<=65535: p.error('collector port must be 1..65535')
    password=os.environ.get('LOCAL_ANALYSIS_PASSWORD')
    if not password: p.error('set LOCAL_ANALYSIS_PASSWORD in the process environment')
    if args.source == 'whatsapp' and not args.session: p.error('--session is required for WhatsApp')
    if args.source == 'telegram' and args.session: p.error('--session applies only to WhatsApp')
    if args.source == 'whatsapp' and args.manual: p.error('--manual applies only to Telegram mode')
    analysis_hook=None
    if args.enable_analysis:
        key=os.environ.get('OPENROUTER_API_KEY')
        if not args.ledger: p.error('--ledger is required with --enable-analysis')
        if not key: p.error('set OPENROUTER_API_KEY in the process environment')
        # find_spec is not enough: a package built for another Python is found but fails to load.
        try: import jsonschema  # noqa: F401
        except ImportError as exc:
            import sys
            p.error(f'jsonschema cannot be loaded ({type(exc).__name__}: {exc}); it is required for OpenRouter response validation. '
                    f'Python: {sys.executable} {sys.version.split()[0]}; install the requirements for this interpreter')
        from .run_analysis import run_analysis
        analysis_hook=partial(run_analysis,api_key=key)

    from .target_config import from_environment
    try: target_client=from_environment(os.environ)
    except ValueError as exc: p.error(str(exc))
    if target_client and not args.ledger: p.error('--ledger is required for configured agent target')
    app=create_app(args.archive,args.state,namespace=args.namespace,password=password,origin=f'http://127.0.0.1:{args.port}',analysis_hook=analysis_hook,ledger_path=args.ledger,target_client=target_client,manual_path=args.manual,collector_port=args.collector_port,source_kind=args.source,source_session=args.session)

    uvicorn.run(app,host='127.0.0.1',port=args.port,access_log=False,log_level='warning',server_header=False)

if __name__=='__main__': main()
