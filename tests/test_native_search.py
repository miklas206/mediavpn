import base64,json
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from mediavpn.search import validate,RPC
from mediavpn.seedbox import RPC_CODE,Seedbox


def test_validation_is_narrow():
    validate('search/start','POST',{'pattern':'Synthetic','plugins':'enabled','category':'all'})
    validate('search/results','GET',{'id':12,'offset':0,'limit':50})
    for path,method,payload in [('search/installPlugin','POST',{'sources':'https://evil/script.py'}),('search/results','GET',{'id':12,'offset':-1,'limit':50}),('search/resolve','POST',{'id':12,'offset':0,'url':'http://localhost'}),('search/enablePlugin','POST',{'names':'../bad','enable':'true'})]:
        with pytest.raises(HTTPException):validate(path,method,payload)
    compile(RPC_CODE,'rpc','exec')


def execute(path,payload,handler):
    namespace={};exec(RPC,namespace)
    calls=[]
    def send(path,body=None):
        calls.append((path,body));return {'status':200,'body':base64.b64encode(json.dumps(handler(path,body)).encode()).decode()}
    result=namespace['native_search'](path,payload,send)
    return json.loads(base64.b64decode(result['body'])),calls


def test_bootstrap_only_installs_missing_original_plugins():
    installed=[{'name':'eztv','enabled':False},{'name':'piratebay','enabled':True}]
    result,calls=execute('search/bootstrap',{},lambda path,body:installed if path=='search/plugins' else {})
    installs=[body.decode() for path,body in calls if path=='search/installPlugin']
    assert len(installs)==5 and all('b67ae21eee8ed26715f31c0c33619dc606dd5f8e' in body for body in installs)
    assert not any(path=='search/enablePlugin' for path,body in calls)
    assert result['plugins'][0]['enabled'] is False


def test_result_resolution_uses_native_index_and_no_download():
    result,calls=execute('search/resolve',{'id':7,'offset':12},lambda path,body:{'results':[{'fileName':'Synthetic','siteUrl':'https://example.org','fileUrl':'magnet:?xt=urn:btih:'+'a'*40}]})
    assert result['magnet'].startswith('magnet:')
    assert calls==[('search/results?id=7&offset=12&limit=1',None)]


def test_search_uses_vpn_gate_without_reconciling_or_mutating_client(tmp_path):
    controller=Seedbox(SimpleNamespace(enabled=True),tmp_path)
    calls=[];controller.reconcile=lambda:calls.append('reconcile');controller.status=lambda **kw:{'ready':False}
    with pytest.raises(HTTPException) as error:controller.rpc('search/start','POST',{'pattern':'Synthetic','plugins':'enabled','category':'all'})
    assert error.value.status_code==409 and calls==[]


def test_native_jobs_keep_their_qbit_session_across_rpc_processes(tmp_path):
    import threading,subprocess,sys
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    from urllib.parse import parse_qs,urlsplit
    state={'logins':0}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            self.rfile.read(int(self.headers.get('Content-Length',0)))
            if self.path.endswith('/auth/login'):
                state['logins']+=1;self.send_response(200);self.send_header('Set-Cookie',f"SID=synthetic-{state['logins']}; Path=/");self.end_headers();self.wfile.write(b'Ok.');return
            self.send_response(200);self.end_headers();self.wfile.write(b'{"id":7}')
        def do_GET(self):
            if self.headers.get('Cookie')!='SID=synthetic-1':self.send_response(403);self.end_headers();return
            self.send_response(200);self.end_headers()
            if '/search/plugins' in self.path:self.wfile.write(b'[{"name":"piratebay","enabled":true}]')
            elif '/search/results' in self.path:self.wfile.write(b'{"status":"Stopped","total":0,"results":[]}')
            else:self.wfile.write(b'v5.1.4')
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    password=tmp_path/'password';password.write_text('synthetic');cookie=tmp_path/'cookies'
    code=RPC_CODE.replace('127.0.0.1:8080',f'127.0.0.1:{server.server_port}').replace('/secrets/qbit-password',str(password)).replace('/config/mediaseed-search.cookies',str(cookie))
    try:
        for path,method,payload in [('search/start','POST',{'pattern':'Synthetic','plugins':'enabled','category':'all'}),('search/results','GET',{'id':7,'offset':0,'limit':50})]:
            body=base64.b64encode(json.dumps({'path':path,'method':method,'payload':payload}).encode()).decode()
            result=json.loads(subprocess.check_output([sys.executable,'-c',code,body],text=True))
            assert result['status']==200
        assert state['logins']==1
        assert cookie.stat().st_mode & 0o777 == 0o600
    finally:server.shutdown();server.server_close()


def run_nova_fixture(tmp_path, source, offset=13):
    """Run a local Nova-style plugin in a real subprocess. No network or client."""
    root = tmp_path / 'nova3'
    (root / 'engines').mkdir(parents=True, exist_ok=True)
    (root / 'engines/synthetic.py').write_text('# test fixture')
    (root / 'nova2dl.py').write_text(source)
    namespace = {}
    exec(RPC.replace('/config/qBittorrent/nova3', str(root)), namespace)

    def send(path):
        assert path == f'search/results?id=42&offset={offset}&limit=1'
        result = {'results': [{'engineName': 'synthetic', 'fileName': 'Open Movie',
                               'fileUrl': 'https://example.invalid/info.html',
                               'siteUrl': 'https://example.invalid'}]}
        return {'body': base64.b64encode(json.dumps(result).encode()).decode()}

    result = namespace['native_search']('search/resolve', {'id': 42, 'offset': offset}, send)
    return json.loads(base64.b64decode(result['body']))


@pytest.mark.parametrize('topic', ['btih:' + 'b' * 40, 'btih:' + 'C' * 32, 'btmh:1220' + 'd' * 64])
def test_nova_can_return_magnet_and_source_instead_of_file(tmp_path, topic):
    magnet = 'magnet:?xt=urn:' + topic + '&dn=Open%20Movie&tr=https%3A%2F%2Ftracker.invalid'
    result = run_nova_fixture(tmp_path, f'import sys\nprint({magnet!r}, sys.argv[2])')
    assert result == {'magnet': magnet, 'name': 'Open Movie', 'siteUrl': 'https://example.invalid'}


def test_nova_still_accepts_file_in_isolated_workspace(tmp_path):
    result = run_nova_fixture(tmp_path, """
import pathlib, tempfile, sys
file = pathlib.Path(tempfile.gettempdir()) / 'test.torrent'
file.write_bytes(b'd4:infodee')
print(file, sys.argv[2])
""")
    assert base64.b64decode(result['base64']) == b'd4:infodee'
    assert 'magnet' not in result


@pytest.mark.parametrize('answer', [
    'magnet:?xt=urn:btih:bad', 'magnet:?xt=urn:btih:' + 'a' * 40 + '&xt=invalid',
    'magnet:?xt=urn:btih:' + 'b' * 40 + '&dn=' + 'x' * 8192, 'https://example.invalid', '',
])
def test_nova_rejects_malformed_and_oversized_results(tmp_path, answer):
    with pytest.raises(ValueError):
        run_nova_fixture(tmp_path, f'print({answer!r})')


def test_nova_cannot_return_file_outside_temporary_directory(tmp_path):
    outside = tmp_path / 'other.torrent'
    outside.write_bytes(b'd4:infodee')
    with pytest.raises(ValueError):
        run_nova_fixture(tmp_path, f'print({str(outside)!r})')


def test_public_observation_only_for_known_search_engines():
    for engine in ('eztv', 'synthetic', 'private-torrents'):
        result, calls = execute('search/resolve', {'id':7,'offset':12}, lambda path,body: {
            'results':[{'fileName':'Synthetic', 'engineName':engine, 'siteUrl':'https://example.invalid',
                        'fileUrl':'magnet:?xt=urn:btih:'+'a'*40}]})
        assert bool(result.get('publicPlugin')) == (engine == 'eztv')
        assert len(calls) == 1
