"""Read verified pieces in the client's own mount namespace, with no listener.

The local peer only uploads blocks to the already-running client. The client
owns the destination files, selection, queue, final hash check and completion.
No caller-supplied path, IP address or block data enters this RPC.
"""

import re
from fastapi import HTTPException


def validate_exchange(payload):
    if (set(payload) != {"source", "target", "sourceAdded", "targetAdded"}
            or any(not isinstance(payload[k], str) or not re.fullmatch("[0-9a-f]{40}", payload[k])
                   for k in ("source", "target"))
            or not payload["source"].strip("0") or not payload["target"].strip("0")
            or payload["source"] == payload["target"]
            or any(type(payload[k]) is not int or payload[k] <= 0 for k in ("sourceAdded", "targetAdded"))):
        raise HTTPException(422, "Two different torrent identities are required")


# Executed by the same unprivileged user as the owned client. Keeping the WebUI
# password, mount paths and peer socket here avoids exposing new service ports.
EXCHANGE_CODE = r'''
def verified_bytes(handed, final):
    # Count the union of the delivered byte ranges in each verified piece.
    # A resumed piece can include data this peer never supplied.
    total=0
    for index,ranges in handed.items():
        if final[index]!=2:continue
        end=0
        for start,stop in sorted(ranges):
            total+=max(0,stop-max(end,start))
            end=max(stop,end)
    return total

def verified_exchange(payload, send):
    import base64,bisect,collections,fcntl,hashlib,ipaddress,json,os,pathlib,re,secrets,socket,stat,struct,time
    deadline=time.monotonic()+7
    def read(path):
        return json.loads(base64.b64decode(send(path)['body'],validate=True))
    def report(status,count=0,offered=0):
        result={'status':status,'confirmed':count,'offered':offered}
        return {'status':200,'body':base64.b64encode(json.dumps(result).encode()).decode()}
    def identity(kind):
        key=payload[kind]
        found=read('torrents/info?hashes='+key+'&filter=all')
        if len(found)!=1:raise ValueError('Missing torrent')
        row=found[0]
        if (row.get('hash')!=key or row.get('infohash_v1')!=key
                or row.get('added_on')!=payload[kind+'Added'] or row.get('has_metadata') is not True):
            raise ValueError('Torrent identity changed')
        return row
    def view(row):
        key=row['hash']
        props=read('torrents/properties?hash='+key)
        length=props.get('piece_size')
        size=row.get('total_size')
        if (type(length) is not int or not 16384<=length<=16777216 or length&(length-1)
                or type(size) is not int or not 0<size<=2**53):
            raise ValueError('Unsupported torrent sizes')
        total=(size+length-1)//length
        if not 1<=total<=131072:raise ValueError('Piece limit exceeded')
        hashes=read('torrents/pieceHashes?hash='+key)
        pieces=read('torrents/pieceStates?hash='+key)
        if (total!=len(hashes) or total!=len(pieces)
                or any(not isinstance(h,str) or not re.fullmatch('[a-f0-9]{40}',h) for h in hashes)
                or any(type(x) is not int or x not in (0,1,2) for x in pieces)):
            raise ValueError('Invalid piece table')
        return [(h,min(length,size-i*length),state) for i,(h,state) in enumerate(zip(hashes,pieces))],length
    target=identity('target')
    source=identity('source')
    if target['state'] not in {'stalledDL','downloading','forcedDL'}:return report('inactive')
    if source['state'] not in {'stalledDL','downloading','forcedDL','stalledUP','uploading','forcedUP','queuedUP'}:
        return report('inactive')
    wanted,block=view(target)
    provided,chunk=view(source)
    if (chunk!=block or len(wanted)!=len(provided)
            or any(t[:2]!=s[:2] for t,s in zip(wanted,provided))):
        return report('waiting')
    usable={(h,n):i for i,(h,n,state) in enumerate(provided) if state==2}
    lead={}
    for i,(h,n,state) in enumerate(wanted):
        if state in (0,1) and (h,n) in usable:lead[i]=usable[h,n]
    if not lead:return report('waiting')
    files=read('torrents/files?hash='+source['hash'])
    if not isinstance(files,list) or not 1<=len(files)<=8192:raise ValueError('Invalid manifest')
    base=source['save_path'] if source['progress']==1 else source.get('download_path') or source['save_path']
    root=pathlib.Path(base)
    if (not root.is_absolute() or not root.is_relative_to('/downloads') or root.resolve(strict=True)!=root
            or not root.is_dir() or root!=pathlib.Path(source['save_path']) and root!=pathlib.Path(source['save_path'])/'.incomplete'):
        raise ValueError('File location changed')
    ends=[];offset=0
    for i,f in enumerate(files):
        n=f.get('size')
        if (f.get('index')!=i or type(n) is not int or n<0 or f.get('priority') not in (1,6,7)
                or n and f.get('piece_range')!=[offset//chunk,(offset+n-1)//chunk]):
            raise ValueError('Non-contiguous or unselected files')
        offset+=n;ends.append(offset)
    if offset!=source['total_size']:raise ValueError('Padding or incomplete file map')
    def part(f,start,n):
        rel=pathlib.PurePosixPath(f['name'])
        if (not rel.parts or rel.is_absolute() or str(rel)!=f['name'] or '\\' in f['name']
                or any(p in {'.','..','.incomplete'} or any(ord(c)<32 for c in p) for p in rel.parts)):
            raise ValueError('Unsafe file name')
        folder=os.open('/',os.O_RDONLY|os.O_DIRECTORY)
        try:
            for p in (*root.parts[1:],*rel.parts[:-1]):
                child=os.open(p,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=folder)
                os.close(folder);folder=child
            flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK
            try:fd=os.open(rel.name,flags,dir_fd=folder)
            except FileNotFoundError:fd=os.open(rel.name+'.!qB',flags,dir_fd=folder)
            try:
                info=os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1
                        or not start+n<=info.st_size<=f['size'] or info.st_dev!=os.stat(root).st_dev):
                    raise ValueError('Unexpected donor file')
                result=os.pread(fd,n,start)
                if len(result)!=n:raise ValueError('Short read')
                return result
            finally:os.close(fd)
        finally:os.close(folder)
    def verified(index):
        pos=lead[index]*chunk
        proof,n,_=wanted[index]
        data=bytearray()
        while len(data)<n:
            if time.monotonic()>=deadline:raise TimeoutError()
            file=bisect.bisect_right(ends,pos)
            length=min(n-len(data),ends[file]-pos)
            data.extend(part(files[file],pos-(ends[file-1] if file else 0),length))
            pos+=length
        if hashlib.sha1(data,usedforsecurity=False).hexdigest()!=proof:
            raise ValueError('Source no longer matches')
        return data

    # qBittorrent listens on the verified VPN address only. The Linux local
    # route delivers the connection to the same namespace. Require a local
    # reverse socket as the same unprivileged user before sending any bytes.
    prefs=read('app/preferences')
    port=prefs.get('listen_port')
    if (prefs.get('current_network_interface')!='tun0' or type(port) is not int
            or not 1<=port<=65535 or prefs.get('encryption')==1 or prefs.get('bittorrent_protocol')==2):
        return report('transport')
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as probe:
        addr=socket.inet_ntoa(fcntl.ioctl(probe.fileno(),0x8915,struct.pack('256s',b'tun0'))[20:24])
    if ipaddress.ip_address(addr).is_unspecified:return report('transport')
    # Never provide more than one bounded round. Each following round needs a
    # new verified VPN observation, identities, active states and piece maps.
    offered=0; announced={}; cached=collections.OrderedDict(); memory=0
    availability=bytearray((len(wanted)+7)//8)
    for i in lead:
        if offered+wanted[i][1]>128*1024**2:break
        offered+=wanted[i][1]
        announced[i]=0
        availability[i//8]|=128>>(i%8)
    if not announced:return report('waiting')
    if identity('target')['state'] not in {'stalledDL','downloading','forcedDL'}:return report('inactive')
    handed={}; sent=0
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as peer:
        def receive(n):
            data=bytearray()
            while len(data)<n:
                remaining=deadline-time.monotonic()
                if remaining<=0:raise TimeoutError()
                peer.settimeout(min(1.7,remaining))
                payload_part=peer.recv(n-len(data))
                if not payload_part:raise EOFError()
                data.extend(payload_part)
            return bytes(data)
        def message(kind,body=b''):
            peer.sendall(struct.pack('>IB',1+len(body),kind)+body)
        try:
            peer.settimeout(1.5)
            peer.setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,b'tun0')
            peer.setsockopt(socket.SOL_SOCKET,socket.SO_DONTROUTE,1)
            peer.setsockopt(socket.IPPROTO_IP,socket.IP_TTL,1)
            peer.bind((addr,0))
            peer.connect((addr,port))
            if peer.getpeername()!=(addr,port) or peer.getsockname()[0]!=addr:return report('transport')
            def endpoint(p):
                return '%08X:%04X'%(struct.unpack('=I',socket.inet_aton(addr))[0],p)
            reverse=[endpoint(port),endpoint(peer.getsockname()[1]),'01']
            with open('/proc/net/tcp',encoding='ascii') as table:
                if not any(row[1:4]==reverse and row[7]==str(os.getuid())
                           for row in (line.split() for line in table) if len(row)>9):
                    return report('transport')
            prefix=b'\x13BitTorrent protocol'
            digest=bytes.fromhex(target['hash'])
            peer.sendall(prefix+bytes(8)+digest+b'-MS0100-'+secrets.token_bytes(12))
            response=receive(68)
            if response[:20]!=prefix or response[28:48]!=digest:return report('transport')
            message(5,availability)
            message(1)
            for _ in range(16000):
                if sent>=128*1024**2 or time.monotonic()>=deadline:break
                length=struct.unpack('>I',receive(4))[0]
                if not length:continue
                if length>32768:raise ValueError('Invalid request length')
                request=receive(length)
                if request[0]==3:break
                if request[0]!=6:continue
                if length!=13:raise ValueError('Invalid block')
                index,start,n=struct.unpack('>III',request[1:])
                if index not in announced or not 1<=n<=16384 or start+n>wanted[index][1]:
                    raise ValueError('Unrequested piece')
                if sent+n>128*1024**2:break
                if index not in cached:
                    data=verified(index)
                    while memory+len(data)>32*1024**2 and cached:
                        memory-=len(cached.popitem(last=False)[1])
                    cached[index]=data;memory+=len(data)
                message(7,request[1:9]+cached[index][start:start+n])
                sent+=n
                handed.setdefault(index,[]).append((start,start+n))
        except (EOFError,TimeoutError,ConnectionError,PermissionError):
            if not sent:return report('transport')
    if not sent:return report('waiting')
    # A peer request alone is not evidence that qBittorrent accepted any data.
    confirmed=0
    for _ in range(20):
        final=read('torrents/pieceStates?hash='+target['hash'])
        if len(final)!=len(wanted):raise ValueError('Torrent changed')
        confirmed=verified_bytes(handed,final)
        if confirmed>=sent or time.monotonic()>=deadline:break
        time.sleep(.125)
    identity('target')
    return report('verified' if confirmed else 'waiting',min(confirmed,sent),sent)
'''
