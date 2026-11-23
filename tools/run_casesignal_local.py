#!/usr/bin/env python3
"""Run the local CaseSignal API with its server-only browser client secret."""
import os
from pathlib import Path

root = Path(__file__).resolve().parents[1]
project = Path(os.environ.get('CASESIGNAL_ROOT', str(Path.home() / 'w/cs/fun/casesignal')))
configuration = root / 'local-runtime/casesignal-browser-server.json'
binary = project / 'CaseSignal.Api/bin/Debug/net10.0/CaseSignal.Api.dll'
if not configuration.is_file() or not binary.is_file():
    raise SystemExit('Run tools/setup_local_plaza_auth.py and build CaseSignal first.')
os.environ['CASESIGNAL_BROWSER_AUTH_CONFIG'] = str(configuration)
os.environ['ASPNETCORE_ENVIRONMENT'] = 'Development'
os.environ['AI__Provider'] = 'demo'
os.chdir(project)
os.execvp('dotnet', ['dotnet', str(binary), '--urls', 'http://127.0.0.1:5076'])
