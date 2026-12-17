"""Restricted access to qBittorrent's native search plugins inside its VPN client."""
import re

from .peer_measurement import valid_group
from fastapi import HTTPException

READS = {'search/plugins', 'search/results', 'search/ranked'}
WRITES = {'search/assist', 'search/refreshPeers', 'search/start', 'search/stop', 'search/delete', 'search/bootstrap', 'search/reset', 'search/resolve', 'search/probe', 'search/probes', 'search/resolveChecked', 'search/enablePlugin'}


def validate(path, method, payload):
    fields = {
        'search/plugins': set(), 'search/bootstrap': set(), 'search/reset': set(),
        'search/start': {'pattern', 'plugins', 'category'},
        'search/assist': {'hash'}, 'search/refreshPeers': {'hash', 'added'},
        'search/results': {'id', 'offset', 'limit'},
        'search/stop': {'id'}, 'search/delete': {'id'},
        'search/probe': {'hash'}, 'search/probes': {'hashes'},
        'search/resolveChecked': {'id', 'offset', 'key'},
        'search/ranked': {'id', 'offset', 'limit', 'sort', 'direction', 'minSeeders'},
        'search/resolve': {'id', 'offset'}, 'search/enablePlugin': {'names', 'enable'},
    }
    if path == 'search/ranked' and payload.get('zeroOnly') is True:
        fields[path].add('zeroOnly')
    if path not in fields or method != ('GET' if path in READS else 'POST') or set(payload) != fields[path]:
        raise HTTPException(422, 'Invalid search operation')
    for key in ('id', 'offset', 'limit'):
        if key in payload and (type(payload[key]) is not int or not 0 <= payload[key] <= (50 if key == 'limit' else 10000 if key == 'offset' else 2147483647)):
            raise HTTPException(422, 'Invalid search page')
    if path == 'search/ranked':
        if (payload['sort'] not in ('seeders', 'leechers', 'size', 'name', 'source', 'original')
                or payload['direction'] not in ('asc', 'desc')
                or type(payload['minSeeders']) is not int or not 0 <= payload['minSeeders'] <= 9999999
                or not payload['limit']):
            raise HTTPException(422, 'Invalid search filter')
    if path in ('search/assist', 'search/refreshPeers') and (
        not isinstance(payload['hash'], str) or not re.fullmatch('[a-f0-9]{40}', payload['hash'])
        or not payload['hash'].strip('0')
        or 'added' in payload and (type(payload['added']) is not int or payload['added'] <= 0)
    ):
        raise HTTPException(422, 'Invalid public helper identity')
    if path == 'search/probes' and not valid_group(payload['hashes']):
        raise HTTPException(422, 'Invalid observation group')
    if path == 'search/resolveChecked' and (not isinstance(payload['key'], str)
            or not re.fullmatch('[a-f0-9]{64}', payload['key'])):
        raise HTTPException(422, 'Invalid search result key')
    if path == 'search/probe' and (not isinstance(payload['hash'], str)
            or not re.fullmatch(r'[a-f0-9]{40}(?:[a-f0-9]{24})?', payload['hash']) or not payload['hash'].strip('0')):
        raise HTTPException(422, 'Invalid observation topic')
    if path == 'search/start':
        if (not isinstance(payload['pattern'], str) or not 2 <= len(payload['pattern'].strip()) <= 200
                or payload['category'] != 'all' or not isinstance(payload['plugins'], str)
                or not re.fullmatch(r'[A-Za-z0-9_]{1,80}', payload['plugins'])):
            raise HTTPException(422, 'Invalid search query')
    if path == 'search/enablePlugin':
        if not isinstance(payload['names'], str) or not re.fullmatch(r'[A-Za-z0-9_]{1,80}', payload['names']) or payload['enable'] not in ('true','false'):
            raise HTTPException(422, 'Invalid plugin selection')


# Runs using the qBittorrent container's shipped Python and Nova downloader.
# URLs and file paths are obtained from an owned native search result, never supplied by the browser.
RPC = r'''
def native_search(path,payload,send):
    import base64,json,os,pathlib,re,subprocess,sys,tempfile,urllib.parse
    def read(operation,values=None):
        return json.loads(base64.b64decode(send(operation+('?' + urllib.parse.urlencode(values) if values else ''))['body']))
    def output(value):return {'status':200,'body':base64.b64encode(json.dumps(value).encode()).decode()}
    if path=='search/reset':
        for job in read('search/status'):
            if type(job.get('id')) is int:
                send('search/delete',urllib.parse.urlencode({'id':job['id']}).encode())
        return output({'reset':True})
    catalog=['eztv','limetorrents','piratebay','solidtorrents','torlock','torrentproject','torrentscsv']
    if path=='search/bootstrap':
        installed={row['name'] for row in read('search/plugins')}
        missing=[name for name in catalog if name not in installed]
        # Preserve installed versions and intentionally disabled plugins on upgrade.
        for name in missing:
            source='https://raw.githubusercontent.com/qbittorrent/search-plugins/b67ae21eee8ed26715f31c0c33619dc606dd5f8e/nova3/engines/'+name+'.py'
            send('search/installPlugin',urllib.parse.urlencode({'sources':source}).encode())
        return output({'plugins':read('search/plugins'),'requested':missing})
    def fingerprint(row):
        # Exclude changing counts. A different file, provider, size or URL must be reviewed again.
        import hashlib
        identity=[row.get(k) for k in ('fileName','siteUrl','fileSize','engineName','fileUrl')]
        return hashlib.sha256(json.dumps(identity,separators=(',',':')).encode()).hexdigest()
    if path=='search/ranked':
        def number(value):
            if type(value) is int and 0<=value<2**63:return value
            if isinstance(value,str) and re.fullmatch('[0-9]{1,18}',value):return int(value)
            return None
        def value(row):
            if field=='index':return row['index']
            v=row.get(field)
            if field=='siteUrl':
                try:v=urllib.parse.urlsplit(v).hostname or v or row.get('engineName')
                except ValueError:v=''
            return v.casefold() if isinstance(v,str) else v
        field={'seeders':'nbSeeders','leechers':'nbLeechers','size':'fileSize',
               'name':'fileName','source':'siteUrl','original':'index'}[payload['sort']]
        offset,limit,minimum=payload['offset'],payload['limit'],payload['minSeeders']
        selected=[]; missing=[]; scanned=0; total=0
        # Work inside the existing, authenticated client. Only the requested page
        # crosses the service boundary. Limit memory even on malformed plugins.
        for _ in range(24):
            page=read('search/results',{'id':payload['id'],'offset':scanned,'limit':500})
            rows=page.get('results',[])[:min(500,10000-scanned)]
            total=max(number(page.get('total')) or 0,scanned+len(rows))
            for raw in rows:
                idx=scanned;scanned+=1
                seeds=number(raw.get('nbSeeders'))
                if payload.get('zeroOnly') and seeds != 0:continue
                if minimum and (seeds is None or seeds<minimum):continue
                item={'index':idx,'key':fingerprint(raw),'fileName':str(raw.get('fileName',''))[:500],
                      'siteUrl':str(raw.get('siteUrl',''))[:500],'engineName':str(raw.get('engineName',''))[:80],
                      'publicPlugin':raw.get('engineName') in catalog,'fileSize':number(raw.get('fileSize')),
                      'nbSeeders':seeds,'nbLeechers':number(raw.get('nbLeechers'))}
                # Share just the exact topic(s) with MediaSeed for fast checks.
                # The full source including trackers is resolved again for add.
                link=raw.get('fileUrl','')
                if item['publicPlugin'] and isinstance(link,str) and link.startswith('magnet:?') and len(link)<=8192:
                    try:
                        topics=urllib.parse.parse_qs(urllib.parse.urlsplit(link).query,max_num_fields=100).get('xt',[])
                        if 1<=len(topics)<=2 and all(re.fullmatch(
                            r'urn:btih:(?:[a-fA-F0-9]{40}|[a-zA-Z2-7]{32})|urn:btmh:1220[a-fA-F0-9]{64}',t) for t in topics):
                            item['topicMagnet']='magnet:?'+urllib.parse.urlencode([('xt',t) for t in topics])
                    except ValueError:pass
                (missing if value(item) in (None,'') else selected).append(item)
            if not rows or scanned>=min(total,10000):break
        selected.sort(key=value,reverse=payload['direction']=='desc')
        selected.extend(missing)
        return output({'results':selected[offset:offset+limit],'total':len(selected),
                       'unfiltered':total,'truncated':scanned<total,'status':page.get('status')})
    if path in ('search/resolve','search/resolveChecked'):
        result=read('search/results',{'id':payload['id'],'offset':payload['offset'],'limit':1})
        rows=result.get('results',[])
        if len(rows)!=1:raise ValueError('Search result expired')
        row=rows[0];link=row.get('fileUrl','')
        public={'name':str(row.get('fileName',''))[:500],'siteUrl':str(row.get('siteUrl',''))[:500]}
        if path=='search/resolveChecked':
            if fingerprint(row)!=payload['key']:return output({'changed':True})
            public['key']=payload['key']
        if row.get('engineName') in catalog:public['publicPlugin']=True
        def magnet_result(value):
            if len(value)>8192 or any(ord(char)<32 for char in value):
                raise ValueError('Invalid magnet length or control character')
            parsed=urllib.parse.urlsplit(value)
            topics=urllib.parse.parse_qs(parsed.query,keep_blank_values=True,max_num_fields=100).get('xt',[])
            if parsed.fragment or not topics or not all(re.fullmatch(
                    r'urn:btih:(?:[a-fA-F0-9]{40}|[a-zA-Z2-7]{32})|urn:btmh:1220[a-fA-F0-9]{64}',topic)
                    for topic in topics):
                raise ValueError('Invalid magnet topic')
            return output({**public,'magnet':value})
        if isinstance(link,str) and link.startswith('magnet:?'):
            return magnet_result(link)
        plugin=row.get('engineName','')
        if not re.fullmatch(r'[A-Za-z0-9_]{1,80}',plugin):raise ValueError('Invalid engine')
        roots=[pathlib.Path('/config/qBittorrent/nova3'),pathlib.Path('/config/qBittorrent/data/nova3'),pathlib.Path('/config/.local/share/qBittorrent/nova3')]
        root=next((p for p in roots if (p/'nova2dl.py').is_file() and (p/'engines'/(plugin+'.py')).is_file()),None)
        if root is None:raise ValueError('Nova downloader unavailable')
        if not isinstance(link,str) or not 1<=len(link)<=8192:raise ValueError('Invalid link')
        with tempfile.TemporaryDirectory(prefix='mediaseed-search-') as temporary:
            result=subprocess.run([sys.executable,'-I','-B','-X','utf8',str(root/'nova2dl.py'),plugin,link],capture_output=True,text=True,timeout=20,cwd=temporary,
                env={**os.environ,'TMPDIR':temporary,'TMP':temporary,'TEMP':temporary})
            if result.returncode or len(result.stdout)>32768:raise ValueError('Plugin could not resolve torrent')
            # Nova prints a magnet OR a temporary filename followed by the source URL.
            target=result.stdout.strip().partition(' ')[0]
            if target.startswith('magnet:?'):
                return magnet_result(target)
            filename=pathlib.Path(target).resolve()
            if not filename.is_relative_to(pathlib.Path(temporary).resolve()) or not filename.is_file():raise ValueError('Invalid torrent path')
            with filename.open('rb') as f:raw=f.read(4*1024*1024+1)
            if len(raw)>4*1024*1024 or not raw.startswith(b'd') or not raw.endswith(b'e'):raise ValueError('Invalid torrent file')
            return output({**public,'base64':base64.b64encode(raw).decode()})
    if path=='search/start':
        enabled={p['name'] for p in read('search/plugins') if p.get('enabled')}
        if payload['plugins']=='MediaSeedPublic':
            only=[name for name in catalog if name in enabled]
            if not only:raise ValueError('No supported public plugins enabled')
            payload=dict(payload,plugins='|'.join(only))
        elif not enabled or (payload['plugins']!='enabled' and payload['plugins'] not in enabled):raise ValueError('No enabled search plugins')
    if path in ('search/plugins','search/results'):
        return send(path+('?' + urllib.parse.urlencode(payload) if payload else ''))
    try:return send(path,urllib.parse.urlencode(payload).encode())
    except urllib.error.HTTPError as error:
        if path in ('search/stop','search/delete') and error.code==404:return output({'ok':True})
        raise
'''
